"""JSON-only LangGraph persistence, fenced by the worker's investigation lease.

The investigation row lock serializes every checkpoint and budget transaction with
cancellation and lease takeover. A checkpoint may outlive its originating attempt,
but a stale attempt can neither read it nor mutate any part of the next attempt.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from henka_backend.application.errors import InvestigationCancelled
from henka_backend.persistence.models import (
    AICheckpoint,
    AICheckpointWrite,
    AIRun,
    Investigation,
    utcnow,
)

if TYPE_CHECKING:
    from henka_backend.jobs.executor import Attempt


def _json(value: Any) -> Any:
    """Copy JSON primitives, rejecting objects, NaN and constructor serialization."""
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _pack(value: Any) -> dict[str, Any]:
    """Encode graph containers explicitly; source dictionaries cannot impersonate tags."""

    def encode(item: Any) -> Any:
        if item is None or type(item) in (bool, int, float, str):
            return ["scalar", _json(item)]
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                raise TypeError("Checkpoint dictionary keys must be strings")
            return ["dict", [[key, encode(item[key])] for key in sorted(item)]]
        for container, tag in (
            (list, "list"),
            (tuple, "tuple"),
            (set, "set"),
            (frozenset, "frozenset"),
        ):
            if type(item) is container:
                values = [encode(value) for value in item]
                if container in (set, frozenset):
                    values.sort(key=lambda value: json.dumps(value, sort_keys=True))
                return [tag, values]
        raise TypeError("Unsupported checkpoint value type")

    return {"encoding_version": 1, "value": encode(value)}


def _unpack(value: Any) -> Any:
    def decode(item: Any) -> Any:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("Invalid checkpoint container")
        tag, data = item
        if tag == "scalar" and (data is None or type(data) in (bool, int, float, str)):
            return _json(data)
        if not isinstance(data, list):
            raise ValueError("Invalid checkpoint container payload")
        if tag == "dict":
            result = {}
            for pair in data:
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or type(pair[0]) is not str
                    or pair[0] in result
                ):
                    raise ValueError("Invalid checkpoint dictionary")
                result[pair[0]] = decode(pair[1])
            return result
        containers = {"list": list, "tuple": tuple, "set": set, "frozenset": frozenset}
        if tag not in containers:
            raise ValueError("Unknown checkpoint container")
        return containers[tag](decode(element) for element in data)

    if (
        not isinstance(value, dict)
        or set(value) != {"encoding_version", "value"}
        or value["encoding_version"] != 1
    ):
        raise ValueError("Unsupported checkpoint encoding")
    return decode(value["value"])


class JSONSerializer:
    def dumps_typed(self, obj: Any) -> tuple[str, bytes]:
        return "json", json.dumps(_pack(obj), ensure_ascii=False, allow_nan=False).encode()

    def loads_typed(self, data: tuple[str, bytes]) -> Any:
        if data[0] != "json":
            raise ValueError("Only JSON checkpoint data is accepted")
        return _unpack(json.loads(data[1]))

    def dumps(self, obj: Any) -> bytes:
        return self.dumps_typed(obj)[1]

    def loads(self, data: bytes) -> Any:
        return self.loads_typed(("json", data))


class FencedAIStorage:
    def __init__(self, attempt: Attempt) -> None:
        self.attempt = attempt

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        with self.attempt.database.session() as session:
            row = session.scalar(
                select(Investigation)
                .where(
                    Investigation.id == self.attempt.investigation_id,
                    Investigation.attempt_id == self.attempt.attempt_id,
                    Investigation.generation == self.attempt.generation,
                    Investigation.status == "running",
                )
                .with_for_update()
            )
            if row is None:
                raise InvestigationCancelled("Investigation attempt is no longer active")
            yield session

    def run(self, session: Session) -> AIRun:
        row = session.get(AIRun, self.attempt.investigation_id)
        if row is None:
            raise ValueError("AI execution identity must be bound before accessing durable state")
        return row


class PostgresBudgetStore(FencedAIStorage):
    """Persist reservations before requests; never reset a recovered run's ledger."""

    def _bind(self, identity: str) -> None:
        if len(identity) != 64 or any(c not in "0123456789abcdef" for c in identity):
            raise ValueError("Invalid AI execution identity")
        with self.transaction() as session:
            row = session.get(AIRun, self.attempt.investigation_id)
            if row is None:
                session.add(
                    AIRun(investigation_id=self.attempt.investigation_id, identity=identity)
                )
            elif row.identity != identity:
                raise ValueError("AI execution configuration changed; refusing incompatible resume")

    async def bind(self, identity: str) -> None:
        await asyncio.to_thread(self._bind, identity)

    def _load(self) -> dict[str, Any] | None:
        with self.transaction() as session:
            return _json(self.run(session).budget)

    async def load(self) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._load)

    def _save(self, state: dict[str, Any]) -> None:
        state = _json(state)
        with self.transaction() as session:
            row = self.run(session)
            row.budget, row.updated_at = state, utcnow()

    async def save(self, state: dict[str, Any]) -> None:
        await asyncio.to_thread(self._save, state)


class PostgresCheckpointSaver(BaseCheckpointSaver[int], FencedAIStorage):
    """Application-owned Postgres saver supporting async graph recovery and peers.

    Checkpoints and pending writes use only JSON data, without pickle or dynamic
    object construction. The saver is bound to one investigation and one attempt.
    """

    def __init__(self, attempt: Attempt) -> None:
        BaseCheckpointSaver.__init__(self, serde=JSONSerializer())
        FencedAIStorage.__init__(self, attempt)

    def _namespace(self, config: RunnableConfig) -> str:
        configurable = config.get("configurable", {})
        if str(configurable.get("thread_id", "")) != self.attempt.investigation_id:
            raise ValueError("Checkpoint thread must match the investigation")
        namespace = str(configurable.get("checkpoint_ns", ""))
        if len(namespace) > 256:
            raise ValueError("Checkpoint namespace exceeds its limit")
        return namespace

    def _config(self, namespace: str, checkpoint_id: str) -> RunnableConfig:
        return {
            "configurable": {
                "thread_id": self.attempt.investigation_id,
                "checkpoint_ns": namespace,
                "checkpoint_id": checkpoint_id,
            }
        }

    def _tuple(self, session: Session, row: AICheckpoint) -> CheckpointTuple:
        writes = session.scalars(
            select(AICheckpointWrite)
            .where(
                AICheckpointWrite.investigation_id == row.investigation_id,
                AICheckpointWrite.namespace == row.namespace,
                AICheckpointWrite.checkpoint_id == row.checkpoint_id,
            )
            .order_by(
                AICheckpointWrite.task_path, AICheckpointWrite.task_id, AICheckpointWrite.index
            )
        ).all()
        return CheckpointTuple(
            self._config(row.namespace, row.checkpoint_id),
            cast(Checkpoint, _unpack(row.checkpoint)),
            cast(CheckpointMetadata, _unpack(row.checkpoint_metadata)),
            self._config(row.namespace, row.parent_checkpoint_id)
            if row.parent_checkpoint_id
            else None,
            [(item.task_id, item.channel, _unpack(item.value)) for item in writes],
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        namespace = self._namespace(config)
        with self.transaction() as session:
            self.run(session)
            query = select(AICheckpoint).where(
                AICheckpoint.investigation_id == self.attempt.investigation_id,
                AICheckpoint.namespace == namespace,
            )
            if checkpoint_id := get_checkpoint_id(config):
                query = query.where(AICheckpoint.checkpoint_id == checkpoint_id)
            row = session.scalar(query.order_by(AICheckpoint.checkpoint_id.desc()).limit(1))
            return self._tuple(session, row) if row else None

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        namespace = self._namespace(config) if config is not None else None
        with self.transaction() as session:
            self.run(session)
            query = select(AICheckpoint).where(
                AICheckpoint.investigation_id == self.attempt.investigation_id
            )
            if namespace is not None:
                query = query.where(AICheckpoint.namespace == namespace)
            if before and (checkpoint_id := get_checkpoint_id(before)):
                query = query.where(AICheckpoint.checkpoint_id < checkpoint_id)
            rows = session.scalars(query.order_by(AICheckpoint.checkpoint_id.desc())).all()
            results: list[CheckpointTuple] = []
            for row in rows:
                if filter and any(
                    _unpack(row.checkpoint_metadata).get(key) != value
                    for key, value in filter.items()
                ):
                    continue
                if limit is not None and len(results) >= limit:
                    break
                results.append(self._tuple(session, row))
        yield from results

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        namespace = self._namespace(config)
        checkpoint_data, metadata_data = _pack(checkpoint), _pack(metadata)
        with self.transaction() as session:
            self.run(session)
            key = (self.attempt.investigation_id, namespace, checkpoint["id"])
            row = session.get(AICheckpoint, key)
            if row is None:
                session.add(
                    AICheckpoint(
                        investigation_id=key[0],
                        namespace=namespace,
                        checkpoint_id=key[2],
                        parent_checkpoint_id=get_checkpoint_id(config),
                        checkpoint=checkpoint_data,
                        checkpoint_metadata=metadata_data,
                    )
                )
            elif row.checkpoint != checkpoint_data or row.checkpoint_metadata != metadata_data:
                raise ValueError("A checkpoint identifier cannot be reused with different state")
        return self._config(namespace, checkpoint["id"])

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        namespace = self._namespace(config)
        checkpoint_id = get_checkpoint_id(config)
        if not checkpoint_id:
            raise ValueError("Pending writes require a checkpoint identifier")
        values = [(channel, _pack(value)) for channel, value in writes]
        with self.transaction() as session:
            self.run(session)
            for index, (channel, value) in enumerate(values):
                write_index = WRITES_IDX_MAP.get(channel, index)
                key = (
                    self.attempt.investigation_id,
                    namespace,
                    checkpoint_id,
                    task_id,
                    write_index,
                )
                row = session.get(AICheckpointWrite, key)
                if row is None:
                    session.add(
                        AICheckpointWrite(
                            investigation_id=key[0],
                            namespace=namespace,
                            checkpoint_id=checkpoint_id,
                            task_id=task_id,
                            index=write_index,
                            task_path=task_path,
                            channel=channel,
                            value=value,
                        )
                    )
                elif write_index < 0:
                    row.channel, row.value, row.task_path = channel, value, task_path

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        results = await asyncio.to_thread(
            lambda: list(self.list(config, filter=filter, before=before, limit=limit))
        )
        for result in results:
            yield result

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)
