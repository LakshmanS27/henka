"""Durable optimization adapters with the same cancellation/takeover fence as AI."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, cast

from henka_contracts import ANALYZER_VERSION, SCHEMA_VERSION
from sqlalchemy import select
from sqlalchemy.orm import Session

from henka_backend.persistence.ai_checkpoints import FencedAIStorage
from henka_backend.persistence.json_blobs import PrivateJSONBlobs
from henka_backend.persistence.models import AIPayload, AIReviewCache, Investigation, Repository

if TYPE_CHECKING:
    from pathlib import Path

    from henka_backend.jobs.executor import Attempt


class _RepositoryDocuments(FencedAIStorage):
    model: type[AIPayload] | type[AIReviewCache]
    namespace: str
    immutable_keys: bool = True

    def __init__(
        self,
        attempt: Attempt,
        *,
        repository: Repository,
        artifact_root: Path,
        review_policy: str,
        source_mode: str,
    ) -> None:
        super().__init__(attempt)
        self.repository_id = repository.id
        self.blobs = PrivateJSONBlobs(artifact_root)
        self.scope = hashlib.sha256(
            json.dumps(
                {
                    "repository": repository.id,
                    "data_policy": repository.data_policy,
                    "review_policy": review_policy,
                    "source_mode": source_mode,
                    "schema_version": SCHEMA_VERSION,
                    "analyzer_version": ANALYZER_VERSION,
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()

    @staticmethod
    def _key(value: str) -> str:
        if not isinstance(value, str) or not value or len(value) > 1024:
            raise ValueError("Invalid review storage key")
        return hashlib.sha256(value.encode()).hexdigest()

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        with super().transaction() as session:
            investigation = session.get(Investigation, self.attempt.investigation_id)
            if investigation is None or investigation.repository_id != self.repository_id:
                raise ValueError("Review storage repository does not match its investigation")
            yield session

    def _get(self, key: str) -> dict[str, Any] | None:
        with self.transaction() as session:
            row = cast(
                AIPayload | AIReviewCache | None,
                session.get(self.model, (self.repository_id, self.scope, self._key(key))),
            )
            return self.blobs.read(row.document) if row else None

    async def get(self, key: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._get, key)

    def _put(self, key: str, value: dict[str, Any]) -> None:
        digest = self._key(key)
        with self.transaction() as session:
            # Serialize competing investigations of one repository before the
            # insert. This keeps immutable first-write semantics on PostgreSQL.
            session.scalar(
                select(Repository).where(Repository.id == self.repository_id).with_for_update()
            )
            row = cast(
                AIPayload | AIReviewCache | None,
                session.get(self.model, (self.repository_id, self.scope, digest)),
            )
            if row is not None:
                if self.immutable_keys and self.blobs.read(row.document) != value:
                    raise ValueError("Immutable payload key was reused with different content")
                if not self.immutable_keys:
                    row.document = self.blobs.put(self.namespace, self.repository_id, value)
                return
            reference = self.blobs.put(self.namespace, self.repository_id, value)
            session.add(
                self.model(
                    repository_id=self.repository_id,
                    scope=self.scope,
                    key=digest,
                    document=reference,
                )
            )

    async def put(self, key: str, value: dict[str, Any]) -> None:
        await asyncio.to_thread(self._put, key, value)


class PostgresReviewCache(_RepositoryDocuments):
    model = AIReviewCache
    namespace = "review-cache"
    immutable_keys = False

    def _get(self, key: str) -> dict[str, Any] | None:
        with self.transaction() as session:
            row = session.get(AIReviewCache, (self.repository_id, self.scope, self._key(key)))
            if row is None:
                return None
            try:
                return self.blobs.read(row.document)
            except (OSError, ValueError):
                # A cache is an optimization, never an authority. Corrupt or
                # obsolete documents become misses without hiding lease errors.
                return None


class PostgresPayloadStore(_RepositoryDocuments):
    model = AIPayload
    namespace = "ai-payloads"
