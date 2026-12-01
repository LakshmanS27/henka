"""Read immutable Git objects without checking out or executing repository content."""

from __future__ import annotations

import hashlib
import io
import os
import re
import selectors
import shutil
import signal
import subprocess
import time
import tokenize
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Literal


class AnalysisError(ValueError):
    """An invalid or unavailable analysis input, safe to report to a caller."""


@dataclass(frozen=True)
class Blob:
    path: str
    sha: str
    source: str
    size: int
    raw: bytes | None = None

    @cached_property
    def lines(self) -> list[str]:
        return self.source.splitlines()


@dataclass
class Snapshot:
    sha: str
    tree_sha: str
    files: dict[str, Blob] = field(default_factory=dict)
    skipped: list[dict[str, str]] = field(default_factory=list)
    total_files: int = 0
    kind: Literal["git", "workspace"] = "git"
    content_hash: str | None = None


class GitRepository:
    """Only fixed, read-only plumbing commands are available through this class.

    Output is drained with hard byte limits to avoid unbounded capture. Git's
    executable helpers, lazy fetching, replace refs, and inherited configuration are
    disabled. The normal analysis path never reads source from the mutable worktree.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        max_files: int = 5000,
        max_file_bytes: int = 1_000_000,
        max_total_bytes: int = 30_000_000,
        timeout: float = 60,
    ) -> None:
        self.path = Path(path).expanduser().resolve(strict=True)
        if not self.path.is_dir():
            raise AnalysisError("Repository path must be a directory")
        self.executable = shutil.which("git")
        if not self.executable:
            raise AnalysisError("Git is not installed")
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.deadline = time.monotonic() + timeout
        self.git_calls = 0
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LC_ALL": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_PAGER": "cat",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_ATTR_NOSYSTEM": "1",
            # Older Git may not recognize GIT_NO_LAZY_FETCH. The transport-level
            # allowlist still blocks ALL remote helpers, including ext commands.
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_PROTOCOL_FROM_USER": "0",
        }
        self._prefix = [
            self.executable,
            "--no-pager",
            "-C",
            str(self.path),
            "-c",
            f"safe.directory={self.path}",
            "-c",
            "core.fsmonitor=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "protocol.allow=never",
            "-c",
            "credential.helper=",
            "-c",
            f"core.attributesFile={os.devnull}",
        ]
        self._run(["rev-parse", "--git-dir"], max_output=8192)

    def _run(
        self,
        args: list[str],
        *,
        input_data: bytes | None = None,
        max_output: int = 8_000_000,
    ) -> bytes:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise AnalysisError("Repository analysis deadline exceeded")
        self.git_calls += 1
        command_deadline = time.monotonic() + min(remaining, 30)
        process = subprocess.Popen(
            [*self._prefix, *args],
            stdin=subprocess.PIPE if input_data else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env,
            cwd="/",
            start_new_session=True,
        )
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        counts = {"stdout": 0, "stderr": 0}
        view = memoryview(input_data or b"")
        position = 0
        try:
            with selectors.DefaultSelector() as selector:
                assert process.stdout is not None and process.stderr is not None
                for output_pipe, label in ((process.stdout, "stdout"), (process.stderr, "stderr")):
                    os.set_blocking(output_pipe.fileno(), False)
                    selector.register(output_pipe, selectors.EVENT_READ, label)
                if process.stdin:
                    os.set_blocking(process.stdin.fileno(), False)
                    selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
                while selector.get_map():
                    wait = command_deadline - time.monotonic()
                    if wait <= 0:
                        raise AnalysisError("Git command exceeded its deadline")
                    for key, _ in selector.select(timeout=min(wait, 0.25)):
                        selected_stream, label = key.fileobj, key.data
                        descriptor = (
                            selected_stream
                            if isinstance(selected_stream, int)
                            else selected_stream.fileno()
                        )
                        if label == "stdin":
                            try:
                                position += os.write(descriptor, view[position : position + 65536])
                            except BrokenPipeError:
                                position = len(view)
                            if position >= len(view):
                                selector.unregister(selected_stream)
                                if process.stdin:
                                    process.stdin.close()
                            continue
                        chunk = os.read(descriptor, 65536)
                        if not chunk:
                            selector.unregister(selected_stream)
                            continue
                        counts[label] += len(chunk)
                        if counts[label] > (max_output if label == "stdout" else 65536):
                            raise AnalysisError("Git output exceeded the configured size limit")
                        (stdout_chunks if label == "stdout" else stderr_chunks).append(chunk)
                process.wait(timeout=max(0.01, command_deadline - time.monotonic()))
            if process.returncode:
                detail = b"".join(stderr_chunks)[:4096].decode("utf-8", "replace").strip()
                raise AnalysisError(f"Git input unavailable: {detail}")
            return b"".join(stdout_chunks)
        except subprocess.TimeoutExpired as exc:
            raise AnalysisError("Git command exceeded its deadline") from exc
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()
            if process.stderr:
                process.stderr.close()

    def resolve(self, ref: str) -> str:
        if not ref or len(ref) > 512 or ref.startswith("-") or any(ord(c) < 32 for c in ref):
            raise AnalysisError("Invalid Git revision")
        sha = (
            self._run(
                ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
                max_output=1024,
            )
            .decode()
            .strip()
        )
        if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha):
            raise AnalysisError("Git revision did not resolve to an object ID")
        return sha

    def merge_base(self, base: str, target: str) -> str:
        return self._run(["merge-base", base, target], max_output=1024).decode().strip()

    def snapshot(self, sha: str, *, priority_paths: set[str] | None = None) -> Snapshot:
        listing = self._run(["ls-tree", "-rlz", sha], max_output=16_000_000)
        result = Snapshot(
            sha=sha,
            tree_sha=self._run(["rev-parse", f"{sha}^{{tree}}"], max_output=1024).decode().strip(),
        )
        selected: list[tuple[str, str, int]] = []
        total = 0
        records = [record for record in listing.split(b"\0") if record]
        if priority_paths:
            records.sort(
                key=lambda record: (
                    record.split(b"\t", 1)[1].decode("utf-8", "surrogateescape")
                    not in priority_paths,
                    record.split(b"\t", 1)[1],
                )
            )
        for record in records:
            if not record:
                continue
            metadata, path_bytes = record.split(b"\t", 1)
            mode, kind, oid, size_text = metadata.decode("ascii").split()
            path = path_bytes.decode("utf-8", "surrogateescape")
            result.total_files += 1
            if not self._safe_path(path):
                result.skipped.append({"path": repr(path), "reason": "unsupported filename"})
                continue
            if mode == "120000" or kind != "blob":
                result.skipped.append({"path": path, "reason": "symlink or submodule"})
                continue
            if not path.endswith(".py"):
                continue
            try:
                byte_count = int(size_text)
            except ValueError as exc:
                raise AnalysisError(
                    f"Required Git blob is missing for {path!r}; implicit remote fetching is disabled"
                ) from exc
            reason = None
            if byte_count > self.max_file_bytes:
                reason = "file byte limit"
            elif len(selected) >= self.max_files:
                reason = "file count limit"
            elif total + byte_count > self.max_total_bytes:
                reason = "snapshot byte limit"
            if reason:
                result.skipped.append({"path": path, "reason": reason})
                continue
            total += byte_count
            selected.append((path, oid, byte_count))
        if not selected:
            return result
        unique = dict.fromkeys(oid for _, oid, _ in selected)
        raw = self._run(
            ["cat-file", "--batch"],
            input_data="".join(f"{oid}\n" for oid in unique).encode("ascii"),
            max_output=total + len(selected) * 200,
        )
        stream = io.BytesIO(raw)
        contents: dict[str, bytes] = {}
        for oid in unique:
            header = stream.readline().decode("ascii").strip().split()
            if len(header) != 3 or header[1] != "blob":
                raise AnalysisError("A required Git blob is missing or not a blob")
            blob_size = int(header[2])
            if blob_size > self.max_file_bytes:
                raise AnalysisError("Git blob exceeds the configured size limit")
            content = stream.read(blob_size)
            if len(content) != blob_size or stream.read(1) != b"\n":
                raise AnalysisError("Incomplete Git blob response")
            hash_function = hashlib.sha256 if len(oid) == 64 else hashlib.sha1
            if hash_function(f"blob {blob_size}\0".encode() + content).hexdigest() != oid:
                raise AnalysisError("Git blob content does not match its immutable object ID")
            contents[oid] = content
        for path, oid, selected_size in selected:
            raw_source = contents[oid]
            if b"\0" in raw_source:
                result.skipped.append({"path": path, "reason": "binary content"})
                continue
            try:
                encoding, _ = tokenize.detect_encoding(io.BytesIO(raw_source).readline)
                source = raw_source.decode(encoding)
            except (SyntaxError, UnicodeError, LookupError):
                result.skipped.append({"path": path, "reason": "unsupported source encoding"})
                continue
            if source.startswith("version https://git-lfs.github.com/spec/v1"):
                result.skipped.append({"path": path, "reason": "Git LFS pointer"})
                continue
            if any(len(line.encode()) > 16_384 for line in source.splitlines()):
                result.skipped.append({"path": path, "reason": "source line byte limit"})
                continue
            result.files[path] = Blob(path, oid, source, selected_size, raw_source)
        return result

    @staticmethod
    def _safe_path(path: str) -> bool:
        return (
            not path.startswith("/")
            and ".." not in path.split("/")
            and not any(0xD800 <= ord(c) <= 0xDFFF for c in path)
        )

    def changed_files(self, base: str, target: str) -> list[dict[str, str]]:
        raw = self._run(
            [
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--name-status",
                "-z",
                "-M",
                "-l200",
                base,
                target,
                "--",
            ],
            max_output=16_000_000,
        )
        values = raw.decode("utf-8", "replace").split("\0")
        files: list[dict[str, str]] = []
        i = 0
        while i < len(values) and values[i]:
            status, path = values[i], values[i + 1]
            i += 2
            old_path = path
            if status.startswith(("R", "C")):
                path = values[i]
                i += 1
            files.append({"status": status, "path": path, "old_path": old_path})
        return files

    def export_snapshot(
        self,
        sha: str,
        destination: str | Path,
        *,
        max_files: int = 20_000,
        max_file_bytes: int = 10_000_000,
        max_total_bytes: int = 100_000_000,
    ) -> dict[str, object]:
        """Export regular tracked bytes for an explicitly enabled sandbox runner.

        This does not use checkout/archive, attributes, filters, or executable bits.
        The destination must be an empty managed directory. Symlinks and gitlinks
        are omitted and reported; source/total limits fail before any files write.
        """
        if (
            not 1 <= max_files <= 50_000
            or not 1 <= max_file_bytes <= 20_000_000
            or not 1 <= max_total_bytes <= 200_000_000
        ):
            raise AnalysisError("Invalid snapshot export limits")
        resolved = self.resolve(sha)
        root = Path(destination).resolve()
        root.mkdir(parents=True, exist_ok=True)
        if not root.is_dir() or any(root.iterdir()):
            raise AnalysisError("Snapshot export destination must be an empty managed directory")
        # The parent stays private on the host; a nonroot sandbox receives only
        # this read-only bind mount and must be able to traverse/read its contents.
        root.chmod(0o755)
        raw_listing = self._run(["ls-tree", "-rlz", resolved], max_output=16_000_000)
        selected: list[tuple[str, str, int]] = []
        skipped: list[dict[str, str]] = []
        total = 0
        for record in raw_listing.split(b"\0"):
            if not record:
                continue
            metadata, raw_path = record.split(b"\t", 1)
            mode, kind, oid, size_text = metadata.decode("ascii").split()
            path = raw_path.decode("utf-8", "surrogateescape")
            if not self._safe_path(path) or ".git" in path.split("/"):
                skipped.append({"path": repr(path), "reason": "unsafe export path"})
                continue
            if mode not in ("100644", "100755") or kind != "blob":
                skipped.append({"path": path, "reason": "symlink or submodule"})
                continue
            try:
                size = int(size_text)
            except ValueError as exc:
                raise AnalysisError(f"Required snapshot export blob is missing: {path!r}") from exc
            if (
                size > max_file_bytes
                or total + size > max_total_bytes
                or len(selected) >= max_files
            ):
                raise AnalysisError("Snapshot export file/byte limit exceeded")
            selected.append((path, oid, size))
            total += size
        unique = dict.fromkeys(oid for _, oid, _ in selected)
        contents: dict[str, bytes] = {}
        if unique:
            data = self._run(
                ["cat-file", "--batch"],
                input_data="".join(f"{oid}\n" for oid in unique).encode("ascii"),
                max_output=total + len(selected) * 200,
            )
            stream = io.BytesIO(data)
            for oid in unique:
                header = stream.readline().decode("ascii").strip().split()
                if len(header) != 3 or header[1] != "blob":
                    raise AnalysisError("A required export blob is missing")
                size = int(header[2])
                if size > max_file_bytes:
                    raise AnalysisError("Snapshot export file byte limit exceeded")
                body = stream.read(size)
                if len(body) != size or stream.read(1) != b"\n":
                    raise AnalysisError("Incomplete export blob response")
                hash_function = hashlib.sha256 if len(oid) == 64 else hashlib.sha1
                if hash_function(f"blob {size}\0".encode() + body).hexdigest() != oid:
                    raise AnalysisError("Export blob does not match its immutable object ID")
                contents[oid] = body
        for path, oid, _ in selected:
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            for parent in target.parents:
                parent.chmod(0o755)
                if parent == root:
                    break
            descriptor = os.open(
                target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
            )
            with os.fdopen(descriptor, "wb") as output:
                output.write(contents[oid])
                os.fchmod(output.fileno(), 0o444)
        return {
            "commit_sha": resolved,
            "file_count": len(selected),
            "total_bytes": total,
            "files": [
                {"path": path, "blob_sha": oid, "bytes": size} for path, oid, size in selected
            ],
            "skipped": skipped,
        }


def stable_id(*parts: object) -> str:
    return hashlib.sha256("\0".join(str(part) for part in parts).encode()).hexdigest()[:24]
