"""Capture bounded working changes without writing Git refs, index, or source.

The bundle is source data, not executable Python or an archive. Workers must load
the server-owned immutable bundle; they never recapture the developer's workspace.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import re
import stat
import time
import tokenize
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from henka_analysis.snapshots.git import AnalysisError, Blob, GitRepository, Snapshot
from henka_contracts import AnalysisLimits, AnalysisRequest

CAPTURE_VERSION = "1"
MAX_BUNDLE_BYTES = 150_000_000
MAX_CANDIDATES = 1000
_SHA = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
_SECRET_VALUE = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})\b"
)


class WorkingCaptureError(AnalysisError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _path(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 4096
        or value.startswith("/")
        or "\\" in value
        or any(part in ("", ".", "..", ".git") for part in value.split("/"))
        or "\x00" in value
        or any(0xD800 <= ord(char) <= 0xDFFF for char in value)
    ):
        raise AnalysisError(
            "Working capture paths must be relative regular paths inside the selected repository"
        )
    return value


def _secret_path(path: str) -> bool:
    parts = [part.casefold() for part in path.split("/")]
    name = parts[-1]
    return (
        any(
            part in {".aws", ".ssh", ".gnupg", ".git", "node_modules", ".venv", "__pycache__"}
            for part in parts
        )
        or name == ".env"
        or name.startswith((".env.", "credentials.", "secrets."))
        or name in {"credentials", "id_rsa", "id_ed25519"}
        or name.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"))
    )


def _fingerprint(info: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_regular(
    root_fd: int, path: str, max_bytes: int
) -> tuple[bytes | None, tuple[int, ...] | None]:
    """Open every ancestor with O_NOFOLLOW; never resolve a source symlink."""
    components = _path(path).split("/")
    descriptor = os.dup(root_fd)
    try:
        try:
            for component in components[:-1]:
                child = os.open(
                    component,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=descriptor,
                )
                os.close(descriptor)
                descriptor = child
            current = os.open(
                components[-1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                dir_fd=descriptor,
            )
        except FileNotFoundError:
            return None, None
        except OSError as exc:
            raise AnalysisError(f"Source path is a symlink or unavailable: {path!r}") from exc
        try:
            before = os.fstat(current)
            if not stat.S_ISREG(before.st_mode):
                raise AnalysisError(f"Source path is not a regular file: {path!r}")
            if before.st_size > max_bytes:
                raise AnalysisError(f"Working file byte limit: {path!r}")
            chunks = []
            count = 0
            while chunk := os.read(current, min(65536, max_bytes + 1 - count)):
                chunks.append(chunk)
                count += len(chunk)
                if count > max_bytes:
                    raise AnalysisError(f"Working file byte limit: {path!r}")
            after = os.fstat(current)
            named = os.stat(components[-1], dir_fd=descriptor, follow_symlinks=False)
            if _fingerprint(before) != _fingerprint(after) or _fingerprint(after) != _fingerprint(
                named
            ):
                raise AnalysisError(f"Working file changed during capture: {path!r}")
            return b"".join(chunks), _fingerprint(after)
        finally:
            os.close(current)
    finally:
        os.close(descriptor)


def _decode(path: str, raw: bytes, *, algorithm: str = "sha1") -> Blob:
    if b"\0" in raw:
        raise AnalysisError("binary content")
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        source = raw.decode(encoding)
    except (SyntaxError, UnicodeError, LookupError) as exc:
        raise AnalysisError("unsupported source encoding") from exc
    if any(len(line.encode()) > 16_384 for line in source.splitlines()):
        raise AnalysisError("source line byte limit")
    if _SECRET_VALUE.search(source):
        raise AnalysisError("possible credential content excluded")
    hash_function = hashlib.sha256 if algorithm == "sha256" else hashlib.sha1
    oid = hash_function(f"blob {len(raw)}\0".encode() + raw).hexdigest()
    return Blob(path, oid, source, len(raw), raw)


def _index(reader: GitRepository) -> tuple[bytes, dict[str, str]]:
    flags = reader._run(["ls-files", "-t", "-z"], max_output=16_000_000)
    if any(record.startswith(b"S ") for record in flags.split(b"\0")):
        raise WorkingCaptureError(
            "sparse_worktree_unsupported",
            "Working captures require a full checkout. Disable sparse checkout or clear skip-worktree flags before retrying; absent sparse files cannot be treated as deletions.",
        )
    raw = reader._run(["ls-files", "--stage", "-z"], max_output=16_000_000)
    paths = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        info, filename = record.split(b"\t", 1)
        mode, _, stage = info.decode("ascii").split()
        if stage != "0":
            raise AnalysisError("Resolve unmerged index entries before capturing working changes")
        name = filename.decode("utf-8", "surrogateescape")
        _path(name)
        paths[name] = mode
    return raw, paths


def _candidates(reader: GitRepository) -> list[str]:
    raw = reader._run(["ls-files", "--others", "--exclude-standard", "-z"], max_output=4_000_000)
    return sorted({name.decode("utf-8", "surrogateescape") for name in raw.split(b"\0") if name})


def _tree(reader: GitRepository, sha: str) -> dict[str, tuple[str, str]]:
    entries = {}
    for record in reader._run(["ls-tree", "-rz", sha], max_output=16_000_000).split(b"\0"):
        if record:
            info, raw_path = record.split(b"\t", 1)
            mode, kind, oid = info.decode("ascii").split()
            path = raw_path.decode("utf-8", "surrogateescape")
            if reader._safe_path(path):
                entries[path] = (mode, oid)
    return entries


def _pack_snapshot(snapshot: Snapshot) -> dict[str, Any]:
    return {
        "sha": snapshot.sha,
        "tree_sha": snapshot.tree_sha,
        "kind": snapshot.kind,
        "content_hash": snapshot.content_hash,
        "total_files": snapshot.total_files,
        "skipped": snapshot.skipped,
        "files": [
            {
                "path": blob.path,
                "blob_sha": blob.sha,
                "content_base64": base64.b64encode(
                    blob.raw if blob.raw is not None else blob.source.encode()
                ).decode("ascii"),
            }
            for blob in sorted(snapshot.files.values(), key=lambda item: item.path)
        ],
    }


@dataclass
class CapturedInput:
    repository_path: str
    base_ref: str
    base_sha: str
    head_sha: str
    effective_base_sha: str
    comparison: str
    base: Snapshot
    target: Snapshot
    changes: list[dict[str, str]]
    manifest_hash: str
    selected_untracked: list[str]
    preview: dict[str, Any]


def capture_working_tree(request: AnalysisRequest) -> dict[str, Any]:
    """Capture tracked filesystem state and explicitly selected untracked Python.

    Git's index only determines tracked membership. Source bytes come from the
    working tree, so staged plus unstaged edits are analyzed together. No files,
    index entries, refs, commits, or stashes are written.
    """
    reader = GitRepository(
        request.repo,
        max_files=request.limits.max_files,
        max_file_bytes=request.limits.max_file_bytes,
        max_total_bytes=request.limits.max_total_bytes,
        timeout=request.limits.timeout_seconds,
    )
    head = reader.resolve("HEAD")
    if request.target not in ("HEAD", head):
        raise AnalysisError(
            "Working changes must be captured from the current HEAD, not another target branch"
        )
    base_sha = reader.resolve(request.base)
    effective = (
        reader.merge_base(base_sha, head) if request.comparison == "merge-base" else base_sha
    )
    initial_index, tracked = _index(reader)
    candidates = _candidates(reader)
    selected = sorted({_path(path) for path in request.untracked_paths})
    if len(selected) > 100 or any(path not in candidates for path in selected):
        raise AnalysisError(
            "Selected untracked paths must currently exist and must not be ignored or tracked"
        )
    changed_names = reader._run(
        [
            "diff",
            "--name-only",
            "-z",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            effective,
            "--",
        ],
        max_output=16_000_000,
    )
    priority_paths = {
        _path(name.decode("utf-8", "surrogateescape"))
        for name in changed_names.split(b"\0")
        if name
    } | set(selected)
    base = reader.snapshot(effective, priority_paths=priority_paths)
    base_entries = _tree(reader, effective)
    exclusions: list[dict[str, str]] = []
    for snapshot in (base,):
        for path, blob in list(snapshot.files.items()):
            if _secret_path(path) or _SECRET_VALUE.search(blob.source):
                snapshot.files.pop(path)
                snapshot.skipped.append({"path": path, "reason": "possible secret source excluded"})
    target = Snapshot(
        sha=head, tree_sha="", kind="workspace", total_files=len(tracked) + len(selected)
    )
    observed: dict[str, tuple[int, ...] | None] = {}
    source_bytes = 0
    observed_manifest: list[dict[str, Any]] = []
    read_bytes = 0
    root_fd = os.open(reader.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    root_identity = _fingerprint(os.fstat(root_fd))[:2]
    try:
        for path in sorted(
            set(tracked) | set(selected),
            key=lambda name: (
                not name.endswith(".py"),
                name not in priority_paths,
                name not in selected,
                name,
            ),
        ):
            if time.monotonic() >= reader.deadline:
                raise AnalysisError("Working capture exceeded its deadline")
            if _secret_path(path):
                exclusions.append(
                    {"path": path, "reason": "possible secret or generated path excluded"}
                )
                continue
            if tracked.get(path) in ("120000", "160000"):
                exclusions.append({"path": path, "reason": "symlink or submodule"})
                continue
            if read_bytes >= request.limits.max_total_bytes or len(observed_manifest) >= 20_000:
                exclusions.append(
                    {"path": path, "reason": "working snapshot total read/file limit"}
                )
                continue
            try:
                raw, fingerprint = _read_regular(root_fd, path, request.limits.max_file_bytes)
            except AnalysisError as exc:
                if "changed during capture" in str(exc):
                    raise
                exclusions.append({"path": path, "reason": str(exc)})
                continue
            observed[path] = fingerprint
            if raw is None:
                if path in selected:
                    raise AnalysisError("Selected untracked file disappeared during capture")
                continue
            read_bytes += len(raw)
            if read_bytes > request.limits.max_total_bytes:
                exclusions.append(
                    {"path": path, "reason": "working snapshot total read byte limit"}
                )
                continue
            if (
                len(target.files) >= request.limits.max_files
                or source_bytes + len(raw) > request.limits.max_total_bytes
            ):
                exclusions.append({"path": path, "reason": "working snapshot file/byte limit"})
                continue
            hash_function = hashlib.sha256 if len(head) == 64 else hashlib.sha1
            oid = hash_function(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            if b"\0" in raw:
                exclusions.append({"path": path, "reason": "binary content excluded"})
                continue
            observed_manifest.append({"path": path, "blob_sha": oid, "bytes": len(raw)})
            if not path.endswith(".py"):
                if path in selected or base_entries.get(path, ("", ""))[1] != oid:
                    exclusions.append(
                        {"path": path, "reason": "unsupported language; Python source only"}
                    )
                continue
            try:
                blob = _decode(path, raw, algorithm="sha256" if len(head) == 64 else "sha1")
            except AnalysisError as exc:
                exclusions.append({"path": path, "reason": str(exc)})
                continue
            target.files[path] = blob
            source_bytes += len(raw)
        # Reopen safely: deletion/replacement/content mutation after an earlier
        # file read must not silently produce a mixed capture.
        for path, fingerprint in observed.items():
            if time.monotonic() >= reader.deadline:
                raise AnalysisError("Working capture exceeded its deadline")
            _, current = _read_regular(root_fd, path, request.limits.max_file_bytes)
            if current != fingerprint:
                raise AnalysisError(f"Working file changed during capture: {path!r}")
        if _fingerprint(os.stat(reader.path, follow_symlinks=False))[:2] != root_identity:
            raise AnalysisError("Repository directory changed during capture")
    finally:
        os.close(root_fd)
    if reader.resolve("HEAD") != head or _index(reader)[0] != initial_index:
        raise AnalysisError("HEAD or index changed during working capture")
    final_candidates = set(_candidates(reader))
    if any(path not in final_candidates for path in selected):
        raise AnalysisError("Untracked selection changed during working capture")
    target.skipped = sorted(exclusions, key=lambda item: (item["path"], item["reason"]))
    raw_changes: list[dict[str, str]] = []
    excluded_paths = {
        item["path"] for item in exclusions if not item["reason"].startswith("unsupported language")
    }
    target_entries = {item["path"]: item["blob_sha"] for item in observed_manifest}
    for path in sorted(base_entries.keys() | target_entries.keys()):
        before = base_entries[path][1] if path in base_entries else None
        after = target_entries.get(path)
        if path in excluded_paths:
            continue
        if before and after and before == after:
            continue
        status = "A" if before is None else "D" if after is None else "M"
        raw_changes.append({"status": status, "old_path": path, "path": path})
    preview_changes = [
        {
            "path": change["path"],
            "status": {"A": "added", "D": "deleted", "M": "modified"}[change["status"]],
            "tracked": change["path"] in tracked or change["path"] in base_entries,
            "selected": change["path"].endswith(".py")
            and (
                change["path"] in tracked
                or change["path"] in base_entries
                or change["path"] in selected
            ),
        }
        for change in raw_changes
    ]
    observed_manifest.sort(key=lambda item: item["path"])
    target.content_hash = _digest(
        {"anchor_sha": head, "files": observed_manifest, "excluded": target.skipped}
    )
    bundle = {
        "schema_version": CAPTURE_VERSION,
        "repository_path": str(reader.path),
        "base_ref": request.base,
        "base_sha": base_sha,
        "head_sha": head,
        "effective_base_sha": effective,
        "comparison": request.comparison,
        "selected_untracked": selected,
        "changed_files": raw_changes,
        "target_manifest": observed_manifest,
        "base_snapshot": _pack_snapshot(base),
        "target_snapshot": _pack_snapshot(target),
        "capture_limits": request.limits.model_dump(),
        "preview": {
            "source_mode": "working-tree",
            "head_sha": head,
            "base_sha": base_sha,
            "effective_base_sha": effective,
            "changed_files": preview_changes,
            "exclusions": target.skipped,
            "untracked_candidates": [name for name in candidates if not _secret_path(name)][
                :MAX_CANDIDATES
            ],
            "untracked_truncated": len(candidates) > MAX_CANDIDATES,
            "selected_untracked": selected,
        },
    }
    # Capture identity intentionally excludes graph/time knobs and candidate-only
    # discovery. An unrelated unselected file cannot invalidate approved source.
    identity = {
        key: value for key, value in bundle.items() if key not in ("capture_limits", "preview")
    }
    bundle["manifest_hash"] = _digest(identity)
    if len(_canonical(bundle)) > MAX_BUNDLE_BYTES:
        raise AnalysisError("Immutable working capture bundle exceeded its byte limit")
    return bundle


def load_working_capture(
    bundle: dict[str, Any], request: AnalysisRequest | None = None
) -> CapturedInput:
    """Validate immutable source, Git-style blob hashes, and canonical manifest."""
    try:
        if (
            len(_canonical(bundle)) > MAX_BUNDLE_BYTES
            or bundle["schema_version"] != CAPTURE_VERSION
        ):
            raise ValueError
        identity = {
            key: value
            for key, value in bundle.items()
            if key not in ("capture_limits", "preview", "manifest_hash")
        }
        if (
            not re.fullmatch(r"[a-f0-9]{64}", bundle["manifest_hash"])
            or _digest(identity) != bundle["manifest_hash"]
        ):
            raise ValueError
        for key in ("base_sha", "head_sha", "effective_base_sha"):
            if not _SHA.fullmatch(bundle[key]):
                raise ValueError
        if bundle["comparison"] not in ("direct", "merge-base"):
            raise ValueError
        limits = AnalysisLimits.model_validate(bundle["capture_limits"])
        snapshots = []
        for label, sha in (("base", bundle["effective_base_sha"]), ("target", bundle["head_sha"])):
            data = bundle[f"{label}_snapshot"]
            if (
                data["sha"] != sha
                or data["kind"] != ("git" if label == "base" else "workspace")
                or len(data["files"]) > limits.max_files
            ):
                raise ValueError
            snapshot = Snapshot(
                sha=sha,
                tree_sha=data["tree_sha"],
                kind=data["kind"],
                total_files=data["total_files"],
                skipped=data["skipped"],
                content_hash=data["content_hash"],
            )
            total = 0
            for item in data["files"]:
                path = _path(item["path"])
                raw = base64.b64decode(item["content_base64"], validate=True)
                total += len(raw)
                if (
                    _secret_path(path)
                    or path in snapshot.files
                    or len(raw) > limits.max_file_bytes
                    or total > limits.max_total_bytes
                ):
                    raise ValueError
                blob = _decode(path, raw, algorithm="sha256" if len(sha) == 64 else "sha1")
                if blob.sha != item["blob_sha"]:
                    raise ValueError
                snapshot.files[path] = blob
            snapshots.append(snapshot)
        target = snapshots[1]
        manifest = bundle["target_manifest"]
        if (
            len(manifest) > 20_000
            or len({_path(item["path"]) for item in manifest}) != len(manifest)
            or any(
                not _SHA.fullmatch(item["blob_sha"])
                or not isinstance(item["bytes"], int)
                or not 0 <= item["bytes"] <= limits.max_file_bytes
                for item in manifest
            )
        ):
            raise ValueError
        declared = {item["path"]: item["blob_sha"] for item in manifest}
        if any(declared.get(path) != blob.sha for path, blob in target.files.items()):
            raise ValueError
        expected_content = _digest(
            {"anchor_sha": bundle["head_sha"], "files": manifest, "excluded": target.skipped}
        )
        if target.content_hash != expected_content:
            raise ValueError
        if request is not None and (
            os.path.abspath(os.path.expanduser(request.repo)) != bundle["repository_path"]
            or request.base not in (bundle["base_ref"], bundle["base_sha"])
            or request.target not in ("HEAD", bundle["head_sha"])
            or request.comparison != bundle["comparison"]
            or sorted(set(request.untracked_paths)) != bundle["selected_untracked"]
        ):
            raise ValueError
        return CapturedInput(
            bundle["repository_path"],
            bundle["base_ref"],
            bundle["base_sha"],
            bundle["head_sha"],
            bundle["effective_base_sha"],
            bundle["comparison"],
            snapshots[0],
            target,
            bundle["changed_files"],
            bundle["manifest_hash"],
            bundle["selected_untracked"],
            bundle["preview"],
        )
    except (KeyError, TypeError, ValueError, binascii.Error, AttributeError) as exc:
        raise AnalysisError(
            "Working capture bundle integrity or request identity is invalid"
        ) from exc


def validate_working_capture(
    bundle: dict[str, Any], request: AnalysisRequest | None = None
) -> dict[str, Any]:
    load_working_capture(bundle, request)
    return bundle


def preview_working_tree(
    repo: str | Path,
    base: str = "HEAD",
    untracked_paths: list[str] | None = None,
    limits: AnalysisLimits | None = None,
    comparison: str = "direct",
) -> dict[str, Any]:
    if comparison not in ("direct", "merge-base"):
        raise AnalysisError("Invalid working preview comparison")
    request = AnalysisRequest(
        repo=str(repo),
        base=base,
        target="HEAD",
        comparison="merge-base" if comparison == "merge-base" else "direct",
        source_mode="working-tree",
        untracked_paths=untracked_paths or [],
        limits=limits or AnalysisLimits(),
    )
    bundle = capture_working_tree(request)
    return {
        **bundle["preview"],
        "capture_hash": bundle["manifest_hash"],
        "scope": {
            "captured_files": len(bundle["target_snapshot"]["files"]),
            "excluded_files": len(bundle["target_snapshot"]["skipped"]),
        },
    }
