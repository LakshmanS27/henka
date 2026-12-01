from __future__ import annotations

import copy
import json

import pytest
from henka_analysis import (
    AnalysisError,
    RepositoryTools,
    analyze,
    capture_working_tree,
    preview_working_tree,
    render_markdown,
    verify_report,
)
from henka_analysis.parsing.parser import parse_snapshot
from henka_analysis.snapshots import working_tree
from henka_analysis.snapshots.git import Blob
from henka_contracts import AnalysisLimits, AnalysisRequest


def request_for(repository, **values):
    return AnalysisRequest(
        repo=str(repository.path), base="HEAD", source_mode="working-tree", **values
    )


def substantive(report):
    data = report.model_dump(mode="json")
    return {
        key: data[key]
        for key in (
            "id",
            "changed_files",
            "changed_symbols",
            "symbols",
            "relationships",
            "impact_paths",
            "evidence",
            "tests",
            "findings",
            "scope",
        )
    }


def test_working_capture_preserves_head_index_and_selects_untracked_explicitly(repository):
    head = repository.commit(
        {
            "lib.py": "def f():\n    return 1\n",
            "gone.py": "def old():\n    return 4\n",
            "README.md": "before\n",
        },
        "base",
    )
    repository.write({"lib.py": "def f():\n    return 2\n"})
    repository.git("add", "lib.py")
    repository.write(
        {
            "lib.py": "def f():\n    return 3\n",
            "new.py": "from lib import f\ndef consumer():\n    return f()\n",
            "unselected.py": "raise RuntimeError('must not capture')\n",
            ".env": "SECRET=never-copy\n",
            "README.md": "after\n",
        }
    )
    (repository.path / "gone.py").unlink()
    index_before = (repository.path / ".git" / "index").read_bytes()
    files_before = {
        path.relative_to(repository.path).as_posix(): path.read_bytes()
        for path in repository.path.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }
    request = request_for(repository, untracked_paths=["new.py"])
    preview = preview_working_tree(repository.path, untracked_paths=["new.py"])
    bundle = capture_working_tree(request)
    assert preview["capture_hash"] == bundle["manifest_hash"]
    assert all(row["selected"] for row in preview["changed_files"] if row["path"].endswith(".py"))
    assert not next(row for row in preview["changed_files"] if row["path"] == "README.md")[
        "selected"
    ]
    assert "unselected.py" not in {item["path"] for item in bundle["target_snapshot"]["files"]}
    assert ".env" not in json.dumps(bundle)
    assert repository.git("rev-parse", "HEAD") == head
    assert (repository.path / ".git" / "index").read_bytes() == index_before
    assert files_before == {
        path.relative_to(repository.path).as_posix(): path.read_bytes()
        for path in repository.path.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }


def test_frozen_working_bundle_replays_without_live_repository(repository):
    head = repository.commit(
        {
            "lib.py": "def f():\n    return 1\n",
            "caller.py": "from lib import f\ndef consumer():\n    return f()\n",
        },
        "base",
    )
    repository.write({"lib.py": "def f():\n    return 2\n"})
    request = request_for(repository)
    bundle = capture_working_tree(request)
    repository.path.rename(repository.path.with_name("unavailable-live-repository"))
    report = analyze(request, working_capture=bundle)
    target = next(item for item in report.snapshots if item.label == "target")
    assert report.target_sha == head and target.kind == "workspace" and target.content_hash
    assert report.workspace_hash == target.content_hash
    assert verify_report(report, working_capture=bundle) == []
    assert verify_report(report)
    context = RepositoryTools(report, working_capture=bundle).get_file_context(
        target.id, "lib.py", 1, 2
    )
    assert "return 2" in context.items[0]["snippet"]
    assert context.items[0]["source_kind"] == "workspace"
    assert "Working snapshot:" in render_markdown(report)


def test_capture_rejects_observed_file_and_index_races(repository, monkeypatch):
    repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    original = working_tree._read_regular
    changed = False

    def racing_read(root, path, maximum):
        nonlocal changed
        result = original(root, path, maximum)
        if not changed and path == "lib.py":
            changed = True
            repository.write({"lib.py": "def f():\n    return 99\n"})
        return result

    monkeypatch.setattr(working_tree, "_read_regular", racing_read)
    with pytest.raises(AnalysisError, match="changed during capture"):
        capture_working_tree(request_for(repository))


def test_capture_excludes_symlink_ancestors_secrets_binary_and_ignored_selection(
    repository, tmp_path
):
    repository.commit({"nested/source.py": "value = 1\n", ".gitignore": "ignored.py\n"}, "base")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "source.py").write_text("PRIVATE_OUTSIDE_SOURCE")
    (repository.path / "nested" / "source.py").unlink()
    (repository.path / "nested").rmdir()
    (repository.path / "nested").symlink_to(outside, target_is_directory=True)
    repository.write({"secret.py": "TOKEN = 'sk-" + "a" * 30 + "'\n", "ignored.py": "value = 1\n"})
    (repository.path / "binary.py").write_bytes(b"x\0y")
    bundle = capture_working_tree(
        request_for(repository, untracked_paths=["secret.py", "binary.py"])
    )
    assert not bundle["target_snapshot"]["files"]
    assert {"nested/source.py", "secret.py", "binary.py"} <= {
        item["path"] for item in bundle["target_snapshot"]["skipped"]
    }
    assert "PRIVATE_OUTSIDE_SOURCE" not in json.dumps(bundle)
    for selected in (["ignored.py"], ["../outside/source.py"], [str(outside / "source.py")]):
        with pytest.raises(AnalysisError):
            capture_working_tree(request_for(repository, untracked_paths=selected))


def test_working_capture_tamper_is_rejected(repository):
    repository.commit({"lib.py": "value = 1\n"}, "base")
    request = request_for(repository)
    bundle = capture_working_tree(request)
    altered = copy.deepcopy(bundle)
    altered["target_snapshot"]["files"][0]["content_base64"] = "ZmFrZQ=="
    with pytest.raises(AnalysisError, match="integrity"):
        analyze(request, working_capture=altered)


def test_sparse_missing_files_are_rejected_instead_of_fabricated_deletions(repository):
    repository.commit({"lib.py": "value = 1\n"}, "base")
    repository.git("update-index", "--skip-worktree", "lib.py")
    (repository.path / "lib.py").unlink()
    with pytest.raises(AnalysisError, match="full checkout") as raised:
        capture_working_tree(request_for(repository))
    assert getattr(raised.value, "code", None) == "sparse_worktree_unsupported"


def test_persistent_cache_cold_warm_equivalence_and_invalidation(repository, tmp_path, monkeypatch):
    base = repository.commit(
        {
            "lib.py": "def f():\n    return 1\n",
            "caller.py": "from lib import f\ndef consumer():\n    return f()\n",
        },
        "base",
    )
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    request = AnalysisRequest(repo=str(repository.path), base=base)
    directory = tmp_path / "private-cache"
    cold = analyze(request, parse_cache=directory)
    warm = analyze(request, parse_cache=directory)
    assert substantive(cold) == substantive(warm)
    assert warm.metadata["parse_cache"]["hits"] > 0
    assert sum(item["workers_started"] for item in warm.metadata["parser_metrics"].values()) == 0
    import henka_analysis.parsing.cache as cache_module

    monkeypatch.setattr(cache_module, "PARSER_CACHE_VERSION", "changed-test-extractor")
    invalidated = analyze(request, parse_cache=directory)
    assert invalidated.metadata["parse_cache"]["hits"] == 0
    assert substantive(invalidated) == substantive(cold)


def test_cache_rejects_corrupt_json_and_does_not_create_inside_repository(repository, tmp_path):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    request = AnalysisRequest(repo=str(repository.path), base=base)
    directory = tmp_path / "cache"
    analyze(request, parse_cache=directory)
    for entry in directory.glob("*.json"):
        entry.write_text("{bad cache; never deserialize executable objects}")
    result = analyze(request, parse_cache=directory)
    assert verify_report(result, repository.path) == []
    assert result.metadata["parse_cache"]["hits"] == 0
    forbidden = repository.path / "must-not-be-created" / "cache"
    result = analyze(request, parse_cache=forbidden)
    assert not forbidden.parent.exists()
    assert not result.metadata["parse_cache"]["enabled"]


def test_changed_files_are_prioritized_under_snapshot_file_budget(repository):
    base = repository.commit(
        {
            "a_unrelated.py": "def unrelated():\n    return 1\n",
            "z_changed.py": "def changed():\n    return 1\n",
        },
        "base",
    )
    repository.commit({"z_changed.py": "def changed():\n    return 2\n"}, "target")
    report = analyze(
        AnalysisRequest(repo=str(repository.path), base=base, limits=AnalysisLimits(max_files=1))
    )
    assert any(symbol.qualified_name == "changed" for symbol in report.symbols)
    assert any(item.change_kind == "modified" for item in report.changed_symbols)


def test_working_changed_files_are_captured_first_under_file_and_byte_budgets(repository):
    repository.commit(
        {
            "aaa_unchanged.py": "#" + "x" * 900 + "\ndef unrelated():\n    return 1\n",
            "zzz_changed.py": "def changed():\n    return 1\n",
        },
        "base",
    )
    repository.write({"zzz_changed.py": "def changed():\n    return 2\n"})
    request = request_for(repository, limits=AnalysisLimits(max_files=1, max_total_bytes=1024))
    bundle = capture_working_tree(request)
    assert [item["path"] for item in bundle["base_snapshot"]["files"]] == ["zzz_changed.py"]
    assert [item["path"] for item in bundle["target_snapshot"]["files"]] == ["zzz_changed.py"]
    report = analyze(request, working_capture=bundle)
    assert any(item.change_kind == "modified" for item in report.changed_symbols)
    assert not report.metadata["incomplete_changes"]


def test_large_valid_files_do_not_starve_later_files_at_old_worker_budget():
    source = "value = helper(value)\n" * 10000
    import hashlib

    blobs = [
        Blob(f"part_{i}.py", hashlib.sha1(source.encode()).hexdigest(), source, len(source))
        for i in range(3)
    ]
    parsed, errors = parse_snapshot(blobs, "snapshot", ["."], timeout=60)
    assert not errors
    assert len(parsed) == 3 and all(item.symbols and not item.diagnostics for item in parsed)


def test_fair_reverse_traversal_covers_distinct_changes_before_fanout(repository):
    callers = "".join(f"def first_{i}():\n    return first()\n" for i in range(20))
    source = (
        "def first():\n    return 1\ndef second():\n    return 1\ndef second_caller():\n    return second()\n"
        + callers
    )
    base = repository.commit({"app.py": source}, "base")
    repository.commit({"app.py": source.replace("return 1", "return 2")}, "target")
    report = analyze(
        AnalysisRequest(
            repo=str(repository.path), base=base, limits=AnalysisLimits(max_consumers=2)
        )
    )
    index = {item.id: item for item in report.symbols}
    consumers = {index[item.consumer_symbol_id].qualified_name for item in report.impact_paths}
    assert "second_caller" in consumers and any(name.startswith("first_") for name in consumers)
    assert report.scope.truncated


def test_validation_advice_groups_related_methods_and_omits_test_helpers(repository):
    base = repository.commit(
        {
            "service.py": "class Service:\n    def first(self):\n        return 1\n    def second(self):\n        return 1\n",
            "tests/helpers.py": "def helper():\n    return 1\n",
        },
        "base",
    )
    repository.commit(
        {
            "service.py": "class Service:\n    def first(self):\n        return 2\n    def second(self):\n        return 2\n",
            "tests/helpers.py": "def helper():\n    return 2\n",
        },
        "target",
    )
    report = analyze(AnalysisRequest(repo=str(repository.path), base=base))
    gaps = [item for item in report.findings if item.category == "test-gap"]
    assert len(gaps) == 1 and len(gaps[0].affected_symbol_ids) == 2
    index = {item.id: item for item in report.symbols}
    assert all(
        index[value].path == "service.py" for item in gaps for value in item.affected_symbol_ids
    )


def test_changed_hunk_after_line_eighty_is_grounded(repository):
    source = "def calculate():\n" + "    # context\n" * 100 + "    return 1\n"
    base = repository.commit({"long.py": source}, "base")
    repository.commit({"long.py": source.replace("return 1", "return 2")}, "target")
    report = analyze(AnalysisRequest(repo=str(repository.path), base=base))
    actual = [item for item in report.evidence if item.kind == "changed_hunk"]
    assert any(item.start_line > 80 and "return 2" in item.snippet for item in actual)
    assert verify_report(report, repository.path) == []
