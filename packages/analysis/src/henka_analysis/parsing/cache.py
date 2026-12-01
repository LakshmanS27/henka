"""Private, bounded JSON cache of snapshot-neutral syntax extraction results."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from henka_analysis.parsing.parser import ParsedFile, rebase_parsed
from henka_analysis.snapshots.git import Blob

PARSER_CACHE_VERSION = "ast-extractor-2"
MAX_ENTRY_BYTES = 12_000_000


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=lambda item: sorted(item) if isinstance(item, set) else item,
    ).encode()


class ParseCache:
    """An optional deployment-owned directory, never an analyzed repository path.

    Private filesystem access is the trust boundary. Hashes detect corruption;
    JSON avoids code deserialization. Cached binding resolution is never reused.
    """

    def __init__(self, directory: str | Path):
        self.directory = Path(directory).expanduser().absolute()
        self.hits = self.misses = self.writes = self.invalid = 0
        self.warnings: list[str] = []
        self.enabled = True
        try:
            if self.directory.is_symlink():
                raise OSError("Cache directory cannot be a symlink")
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            info = self.directory.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise OSError("Cache directory must be private and owned by the worker")
        except OSError:
            self.enabled = False
            self.warnings.append(
                "Private parsing cache is unavailable; extraction will run normally"
            )

    def _key(self, blob: Blob, roots: list[str]) -> str:
        return hashlib.sha256(
            _canonical(
                {
                    "version": PARSER_CACHE_VERSION,
                    "python": list(sys.version_info[:2]),
                    "blob": blob.sha,
                    "path": blob.path,
                    "roots": roots,
                }
            )
        ).hexdigest()

    def get(self, blob: Blob, roots: list[str], snapshot_id: str) -> ParsedFile | None:
        if not self.enabled:
            self.misses += 1
            return None
        key = self._key(blob, roots)
        descriptor: int | None = None
        try:
            descriptor = os.open(
                self.directory / f"{key}.json",
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            )
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o022
                or info.st_size > MAX_ENTRY_BYTES
            ):
                raise ValueError
            with os.fdopen(descriptor, "rb") as stream:
                descriptor = None
                raw = stream.read(MAX_ENTRY_BYTES + 1)
            if len(raw) > MAX_ENTRY_BYTES:
                raise ValueError
            value = json.loads(raw)
            if (
                set(value) != {"version", "key", "payload", "checksum"}
                or value["version"] != PARSER_CACHE_VERSION
                or value["key"] != key
                or hashlib.sha256(_canonical(value["payload"])).hexdigest() != value["checksum"]
            ):
                raise ValueError
            payload = value["payload"]
            expected = set(ParsedFile.__dataclass_fields__)
            if (
                not isinstance(payload, dict)
                or set(payload) != expected
                or payload["path"] != blob.path
            ):
                raise ValueError
            parsed = ParsedFile(**payload)
            for scope in parsed.scopes.values():
                scope["locals"] = set(scope["locals"])
            # Validate IDs/shape using the same rebasing operation used for
            # fresh syntax. Any missing reference makes this a cache miss.
            parsed = rebase_parsed(parsed, snapshot_id)
            self.hits += 1
            return parsed
        except FileNotFoundError:
            self.misses += 1
            return None
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            self.invalid += 1
            self.misses += 1
            return None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def put(self, blob: Blob, roots: list[str], parsed: ParsedFile) -> None:
        if not self.enabled:
            return
        temporary: str | None = None
        try:
            payload = asdict(rebase_parsed(parsed, "cache"))
            key = self._key(blob, roots)
            raw = _canonical(
                {
                    "version": PARSER_CACHE_VERSION,
                    "key": key,
                    "payload": payload,
                    "checksum": hashlib.sha256(_canonical(payload)).hexdigest(),
                }
            )
            if len(raw) > MAX_ENTRY_BYTES:
                return
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as stream:
                temporary = stream.name
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.directory / f"{key}.json")
            self.writes += 1
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            self.warnings.append("Parsing cache write skipped; extracted results remain available")
        finally:
            if temporary is not None:
                try:
                    Path(temporary).unlink(missing_ok=True)
                except OSError:
                    pass
