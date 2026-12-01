import pytest
from henka_contracts import (
    AnalysisLimits,
    AnalysisReport,
    AnalysisRequest,
    Snapshot,
    SourceLocation,
)
from pydantic import ValidationError


def test_inverted_source_span_rejected():
    with pytest.raises(ValidationError):
        SourceLocation(path="pricing.py", start_line=9, end_line=3)


def test_unsafe_resource_limits_rejected():
    for value in (0, -1, 11):
        with pytest.raises(ValidationError):
            AnalysisLimits(max_depth=value)


def test_unknown_request_fields_fail_closed():
    with pytest.raises(ValidationError):
        AnalysisRequest(repo="/tmp/repo", arbitrary_shell="echo unsafe")


def test_serialization_contract_requires_emitted_collections():
    schema = AnalysisReport.model_json_schema(mode="serialization")
    assert {"evidence", "findings", "impact_paths", "scope", "usage"} <= set(schema["required"])


def test_old_snapshot_defaults_to_git_and_workspace_has_separate_content_identity():
    saved = {"id": "s1", "commit_sha": "a" * 40, "label": "target"}
    assert Snapshot.model_validate(saved).kind == "git"
    workspace = Snapshot.model_validate(
        saved | {"kind": "workspace", "content_hash": "b" * 64, "base_commit_sha": "a" * 40}
    )
    restored = Snapshot.model_validate_json(workspace.model_dump_json())
    assert restored.kind == "workspace"
    assert restored.commit_sha == "a" * 40
    assert restored.content_hash == "b" * 64


def test_workspace_selection_is_explicit_and_bounded():
    assert AnalysisRequest(repo="/tmp/repo").source_mode == "committed"
    assert AnalysisRequest(repo="/tmp/repo", source_mode="working-tree").untracked_paths == []
    with pytest.raises(ValidationError):
        AnalysisRequest(repo="/tmp/repo", untracked_paths=[f"file{i}.py" for i in range(101)])
