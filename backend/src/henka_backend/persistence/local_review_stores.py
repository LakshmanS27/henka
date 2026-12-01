"""Private file adapters keep the optional AI CLI independent of PostgreSQL."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from henka_contracts import ANALYZER_VERSION, SCHEMA_VERSION

from henka_backend.application.artifacts import atomic_write
from henka_backend.persistence.json_blobs import PrivateJSONBlobs


class LocalReviewDocuments:
    def __init__(
        self,
        root: Path,
        *,
        repository: str,
        review_policy: str,
        source_mode: str,
        payload: bool = False,
    ) -> None:
        self.root = root.resolve()
        if self.root.is_relative_to(Path(repository).resolve()):
            raise ValueError("Review cache storage must stay outside the selected repository")
        self.scope = hashlib.sha256(
            json.dumps(
                {
                    "repository": repository,
                    "review_policy": review_policy,
                    "source_mode": source_mode,
                    "schema": SCHEMA_VERSION,
                    "analyzer": ANALYZER_VERSION,
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        self.namespace = "local-payloads" if payload else "local-review-cache"
        self.payload = payload
        self.blobs = PrivateJSONBlobs(self.root)

    def _index(self, key: str) -> Path:
        if not key or len(key) > 1024:
            raise ValueError("Invalid local review storage key")
        path = (
            self.root
            / "index"
            / self.namespace
            / self.scope
            / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        )
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ValueError("Local review index escaped its storage root")
        return path

    def _read(self, index: Path) -> dict[str, Any]:
        descriptor = os.open(index, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as source:
            data = source.read(4097)
        if len(data) > 4096:
            raise ValueError("Local review index exceeds its size limit")
        reference = json.loads(data)
        if reference.get("namespace") != self.namespace or reference.get("owner") != self.scope:
            raise ValueError("Local review index belongs to a different scope")
        return self.blobs.read(reference)

    def _get(self, key: str) -> dict[str, Any] | None:
        try:
            return self._read(self._index(key))
        except FileNotFoundError:
            return None
        except (ValueError, OSError):
            if self.payload:
                raise
            return None

    async def get(self, key: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._get, key)

    def _put(self, key: str, value: dict[str, Any]) -> None:
        index = self._index(key)
        index.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(
            index.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(descriptor, "w") as lock:
            deadline = time.monotonic() + 2
            while True:
                try:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Local review cache lock deadline exceeded") from None
                    time.sleep(0.05)
            if index.exists() and self.payload:
                if self._read(index) != value:
                    raise ValueError("Immutable payload key was reused with different content")
                return
            reference = self.blobs.put(self.namespace, self.scope, value)
            atomic_write(index, json.dumps(reference, sort_keys=True).encode())

    async def put(self, key: str, value: dict[str, Any]) -> None:
        try:
            await asyncio.to_thread(self._put, key, value)
        except (OSError, ValueError):
            if self.payload:
                raise
