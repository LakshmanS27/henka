"""Map structural changes across separately pinned snapshots."""

from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher
from typing import Any, Literal

from henka_analysis.evidence.ledger import EvidenceLedger
from henka_analysis.snapshots.git import Snapshot, stable_id
from henka_contracts import ChangedSymbol, FileChange, Symbol


def map_changes(
    raw_changes: list[dict[str, str]],
    base: Snapshot,
    target: Snapshot,
    base_symbols: list[Symbol],
    target_symbols: list[Symbol],
    ledger: EvidenceLedger,
    incomplete: list[dict[str, Any]] | None = None,
) -> tuple[list[FileChange], list[ChangedSymbol]]:
    old_files: dict[str, list[Symbol]] = defaultdict(list)
    new_files: dict[str, list[Symbol]] = defaultdict(list)
    for symbol in base_symbols:
        old_files[symbol.path].append(symbol)
    for symbol in target_symbols:
        new_files[symbol.path].append(symbol)
    files: list[FileChange] = []
    changes: list[ChangedSymbol] = []
    for raw in raw_changes:
        code = raw["status"][0]
        status_map: dict[
            str, Literal["added", "modified", "deleted", "renamed", "type_changed"]
        ] = {"A": "added", "D": "deleted", "R": "renamed", "T": "type_changed"}
        kind = status_map.get(code, "modified")
        old_path = None if code == "A" else raw["old_path"]
        new_path = None if code == "D" else raw["path"]
        additions = deletions = 0
        opcodes = []
        if (old_path and old_path in base.files) or (new_path and new_path in target.files):
            old_source = base.files[old_path].source if old_path in base.files else ""
            new_source = target.files[new_path].source if new_path in target.files else ""
            opcodes = SequenceMatcher(
                None, old_source.splitlines(), new_source.splitlines()
            ).get_opcodes()
            for tag, i1, i2, j1, j2 in opcodes:
                if tag in ("replace", "delete"):
                    deletions += i2 - i1
                if tag in ("replace", "insert"):
                    additions += j2 - j1
        files.append(
            FileChange(
                status=kind,
                old_path=old_path,
                new_path=new_path,
                additions=additions,
                deletions=deletions,
            )
        )
        # Missing syntax on an existing side means parse/exclusion failure, not
        # proof that every definition was added or removed in the other snapshot.
        if (old_path is not None and old_path not in old_files) or (
            new_path is not None and new_path not in new_files
        ):
            continue
        old_groups: dict[tuple[str, str], list[Symbol]] = defaultdict(list)
        new_groups: dict[tuple[str, str], list[Symbol]] = defaultdict(list)
        for symbol in old_files.get(old_path or "", []):
            key = ("<module>" if symbol.kind == "module" else symbol.qualified_name, symbol.kind)
            old_groups[key].append(symbol)
        for symbol in new_files.get(new_path or "", []):
            key = ("<module>" if symbol.kind == "module" else symbol.qualified_name, symbol.kind)
            new_groups[key].append(symbol)
        for group_key in sorted(old_groups.keys() | new_groups.keys()):
            old = old_groups.get(group_key, [])
            new = new_groups.get(group_key, [])
            # Duplicate definitions are position-matched, never name-collapsed.
            for position in range(max(len(old), len(new))):
                before = old[position] if position < len(old) else None
                after = new[position] if position < len(new) else None
                if (
                    before
                    and after
                    and before.syntax_hash == after.syntax_hash
                    and kind != "renamed"
                ):
                    continue
                change_kind: Literal["added", "modified", "deleted", "renamed"]
                if before and after:
                    change_kind = "renamed" if kind == "renamed" else "modified"
                    if before.signature != after.signature:
                        reason = f"Signature changed from {before.signature or '(module)'} to {after.signature or '(module)'}"
                    elif kind == "renamed":
                        reason = "Definition moved with a Git-detected file rename; behavior may also have changed"
                    else:
                        reason = "Normalized Python syntax changed"
                elif before:
                    change_kind, reason = "deleted", "Definition is absent from the target snapshot"
                else:
                    change_kind, reason = "added", "Definition is new in the target snapshot"
                if len(old) > 1 or len(new) > 1:
                    reason += "; duplicate qualified definitions have ambiguous cross-snapshot correspondence"
                evidence_ids = []
                for version_symbol in (before, after):
                    if version_symbol:
                        evidence_id = ledger.try_add(
                            version_symbol.snapshot_id,
                            version_symbol.path,
                            version_symbol.start_line,
                            version_symbol.end_line,
                            "changed_definition",
                            symbol_id=version_symbol.id,
                            description=f"{change_kind} definition: {version_symbol.qualified_name}",
                        )
                        if evidence_id is not None:
                            evidence_ids.append(evidence_id)
                if len(evidence_ids) < int(before is not None) + int(after is not None):
                    continue
                change_id = stable_id(
                    before.id if before else "", after.id if after else "", change_kind
                )
                for version_symbol, offset in ((before, 1), (after, 3)):
                    if version_symbol is None:
                        continue
                    captured_hunks = 0
                    for opcode in opcodes:
                        if opcode[0] == "equal":
                            continue
                        _, old_first, old_last, new_first, new_last = opcode
                        first, last = (
                            (old_first + 1, old_last) if offset == 1 else (new_first + 1, new_last)
                        )
                        last = max(first, last)
                        if last < version_symbol.start_line or first > version_symbol.end_line:
                            continue
                        if captured_hunks >= 20:
                            if incomplete is not None:
                                incomplete.append(
                                    {
                                        "path": version_symbol.path,
                                        "change_id": change_id,
                                        "stage": "evidence",
                                        "reason": "Changed hunk count exceeded the bounded evidence allocation",
                                    }
                                )
                            break
                        hunk_start = max(version_symbol.start_line, first - 3)
                        hunk_end = min(version_symbol.end_line, last + 3)
                        hunk_id = ledger.try_add(
                            version_symbol.snapshot_id,
                            version_symbol.path,
                            hunk_start,
                            hunk_end,
                            "changed_hunk",
                            symbol_id=version_symbol.id,
                            description=f"Actual {change_kind} source hunk in {version_symbol.qualified_name}",
                        )
                        captured_hunks += 1
                        if hunk_id is not None:
                            evidence_ids.append(hunk_id)
                        if hunk_id is None or ledger.records[hunk_id].end_line < min(
                            last, version_symbol.end_line
                        ):
                            if incomplete is not None:
                                incomplete.append(
                                    {
                                        "path": version_symbol.path,
                                        "change_id": change_id,
                                        "stage": "evidence",
                                        "reason": "Actual changed source exceeds the excerpt/evidence byte or line limit",
                                    }
                                )
                changes.append(
                    ChangedSymbol(
                        id=change_id,
                        base_symbol_id=before.id if before else None,
                        target_symbol_id=after.id if after else None,
                        change_kind=change_kind,
                        reason=reason,
                        evidence_ids=list(dict.fromkeys(evidence_ids)),
                    )
                )
    return files, sorted(changes, key=lambda item: item.id)
