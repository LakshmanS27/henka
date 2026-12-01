"""Evidence is minted only from immutable, locally available source blobs."""

from __future__ import annotations

import hashlib
from typing import Literal

from henka_analysis.snapshots.git import AnalysisError, Blob, stable_id
from henka_contracts import Evidence


class EvidenceLedger:
    MAX_BYTES = 20_000_000

    def __init__(
        self,
        snapshots: dict[str, tuple[str, dict[str, Blob]]],
        *,
        source_kinds: dict[str, Literal["git", "workspace"]] | None = None,
    ) -> None:
        self.snapshots = snapshots
        self.records: dict[str, Evidence] = {}
        self.total_bytes = 0
        self.truncated = False
        self.source_kinds = source_kinds or {}

    def add(
        self,
        snapshot_id: str,
        path: str,
        start: int,
        end: int,
        kind: str,
        *,
        symbol_id: str | None = None,
        description: str = "",
        reliability: Literal["observed", "inferred", "candidate"] = "observed",
    ) -> str:
        sha, blobs = self.snapshots[snapshot_id]
        blob = blobs[path]
        lines = blob.lines
        start = max(1, min(start, max(1, len(lines))))
        end = max(start, min(end, len(lines), start + 79))
        selected: list[str] = []
        byte_count = 0
        for line in lines[start - 1 : end]:
            required = len(line.encode()) + bool(selected)
            if byte_count + required > 16_384:
                break
            selected.append(line)
            byte_count += required
        if lines and not selected:
            raise AnalysisError("Evidence source line exceeds its byte limit")
        end = start + max(0, len(selected) - 1)
        snippet = "\n".join(selected)
        evidence_id = stable_id(snapshot_id, path, start, end, kind, symbol_id)
        if evidence_id in self.records:
            return evidence_id
        if self.total_bytes + byte_count > self.MAX_BYTES:
            self.truncated = True
            raise AnalysisError("Evidence ledger byte limit reached")
        self.total_bytes += byte_count
        self.records.setdefault(
            evidence_id,
            Evidence(
                id=evidence_id,
                snapshot_id=snapshot_id,
                commit_sha=sha,
                blob_sha=blob.sha,
                path=path,
                symbol_id=symbol_id,
                start_line=start,
                end_line=end,
                kind=kind,
                snippet=snippet,
                snippet_hash=hashlib.sha256(snippet.encode()).hexdigest(),
                description=description,
                reliability=reliability,
                source_kind=self.source_kinds.get(snapshot_id, "git"),
            ),
        )
        return evidence_id

    def try_add(
        self,
        snapshot_id: str,
        path: str,
        start: int,
        end: int,
        kind: str,
        *,
        symbol_id: str | None = None,
        description: str = "",
        reliability: Literal["observed", "inferred", "candidate"] = "observed",
    ) -> str | None:
        try:
            return self.add(
                snapshot_id,
                path,
                start,
                end,
                kind,
                symbol_id=symbol_id,
                description=description,
                reliability=reliability,
            )
        except AnalysisError:
            self.truncated = True
            return None
