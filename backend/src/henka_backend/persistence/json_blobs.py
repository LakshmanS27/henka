"""Private immutable JSON documents addressed by their serialized content hash.

Only an owner identity, a fixed namespace and a digest select a file. References
cannot supply a filesystem path. No pickle or executable object codec is used.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from henka_backend.application.artifacts import atomic_write

_IDENTITY = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class PrivateJSONBlobs:
    def __init__(self, root: Path, *, max_bytes: int = 200_000_000) -> None:
        self.root = root.resolve() / "immutable"
        self.max_bytes = max_bytes

    def _path(self, namespace: str, owner: str, digest: str) -> Path:
        if (
            not _IDENTITY.fullmatch(namespace)
            or not _IDENTITY.fullmatch(owner)
            or not _DIGEST.fullmatch(digest)
        ):
            raise ValueError("Invalid immutable document reference")
        path = self.root / namespace / owner / f"{digest}.json"
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ValueError("Immutable document reference escaped its storage root")
        return path

    def put(self, namespace: str, owner: str, value: dict[str, Any]) -> dict[str, Any]:
        content = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
        if len(content) > self.max_bytes:
            raise ValueError("Immutable JSON document exceeds its byte limit")
        digest = hashlib.sha256(content).hexdigest()
        path = self._path(namespace, owner, digest)
        if path.exists():
            self.read(
                {"namespace": namespace, "owner": owner, "sha256": digest, "bytes": len(content)}
            )
        else:
            atomic_write(path, content)
        return {"namespace": namespace, "owner": owner, "sha256": digest, "bytes": len(content)}

    def read(self, reference: dict[str, Any]) -> dict[str, Any]:
        path = self.path(reference)
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > self.max_bytes:
                raise ValueError("Invalid immutable JSON document")
            content = source.read(self.max_bytes + 1)
        if (
            len(content) > self.max_bytes
            or len(content) != reference.get("bytes")
            or hashlib.sha256(content).hexdigest() != reference.get("sha256")
        ):
            raise ValueError("Immutable JSON document integrity check failed")
        value = json.loads(content)
        if not isinstance(value, dict):
            raise ValueError("Immutable JSON document must contain an object")
        return value

    def path(self, reference: dict[str, Any]) -> Path:
        return self._path(
            str(reference.get("namespace", "")),
            str(reference.get("owner", "")),
            str(reference.get("sha256", "")),
        )

    def discard(self, reference: dict[str, Any], *, namespace: str, owner: str) -> None:
        if reference.get("namespace") != namespace or reference.get("owner") != owner:
            raise ValueError("Document cleanup must match its owning investigation")
        self.path(reference).unlink(missing_ok=True)
