from __future__ import annotations

import hashlib
import subprocess
import sys

import pytest
from henka_analysis import AnalysisError, RepositoryTools, analyze, render_markdown, verify_report
from henka_contracts import AnalysisLimits, AnalysisRequest


def investigate(repository, base: str, **kwargs):
    return analyze(AnalysisRequest(repo=str(repository.path), base=base, target="HEAD", **kwargs))


def consumer_names(report):
    symbols = {item.id: item for item in report.symbols}
    return {
        symbols[path.consumer_symbol_id].qualified_name
        for path in report.impact_paths
        if symbols[path.consumer_symbol_id].kind != "module"
    }


def test_return_contract_and_indirect_tests_are_grounded(repository):
    base = repository.commit(
        {
            "pricing.py": "def discount(customer, total):\n    if customer.is_premium:\n        return total * .2\n    return total * .05\n",
            "checkout.py": "from pricing import discount\ndef checkout(c, total):\n    return total - discount(c, total)\ndef invoice(c, total):\n    return checkout(c, total)\n",
            "tests/test_checkout.py": "from checkout import checkout\ndef test_checkout():\n    assert checkout(None, 100) == 95\n",
        },
        "base",
    )
    repository.commit(
        {
            "pricing.py": "def discount(customer, total):\n    if customer.is_premium:\n        return 20\n    return 5\n"
        },
        "target",
    )
    status_before = repository.git("status", "--porcelain")
    report = investigate(repository, base)
    assert {"checkout", "invoice", "test_checkout"} <= consumer_names(report)
    assert any(
        finding.category == "return-contract" and finding.status == "supported-risk"
        for finding in report.findings
    )
    assert report.tests and all(test.status == "inspected" for test in report.tests)
    assert verify_report(report, repository.path) == []
    assert repository.git("status", "--porcelain") == status_before
    for path in report.impact_paths:
        assert path.symbol_ids[0] == path.changed_symbol_id
        assert path.symbol_ids[-1] == path.consumer_symbol_id
    markdown = render_markdown(report)
    assert "not executed" in markdown and "Return behavior changed" in markdown
    assert report.metadata["test_execution"] == "not-run"


def test_deleted_symbol_keeps_base_callers(repository):
    base = repository.commit(
        {
            "lib.py": "def old():\n    return 1\n",
            "app.py": "from lib import old\ndef consumer():\n    return old()\n",
        },
        "base",
    )
    repository.commit({"lib.py": "# old was removed\n"}, "removed")
    report = investigate(repository, base)
    assert "consumer" in consumer_names(report)
    base_id = next(item.id for item in report.snapshots if item.label == "base")
    assert any(path.snapshot_id == base_id for path in report.impact_paths)
    assert any(
        edge.target_name == "old" and edge.resolution == "unresolved"
        for edge in report.relationships
        if edge.snapshot_id != base_id
    )
    assert any(change.change_kind == "deleted" for change in report.changed_symbols)


def test_aliases_relative_imports_and_module_attribute_calls(repository):
    base = repository.commit(
        {
            "src/shop/__init__.py": "",
            "src/shop/pricing.py": "def discount():\n    return 1\n",
            "src/shop/checkout.py": "from .pricing import discount as reduce\nfrom . import pricing\ndef checkout():\n    return reduce() + pricing.discount()\n",
        },
        "base",
    )
    repository.commit({"src/shop/pricing.py": "def discount():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    assert "checkout" in consumer_names(report)
    target_id = next(item.id for item in report.snapshots if item.label == "target")
    resolved = [
        edge
        for edge in report.relationships
        if edge.snapshot_id == target_id
        and edge.relation == "calls"
        and edge.resolution == "resolved_static"
    ]
    assert {"reduce", "pricing.discount"} <= {edge.target_name for edge in resolved}


def test_shadowing_does_not_invent_global_calls(repository):
    base = repository.commit(
        {
            "lib.py": "def f():\n    return 1\n",
            "app.py": "from lib import f\ndef consumer(f):\n    return f()\ndef local():\n    f = lambda: 3\n    return f()\n",
        },
        "base",
    )
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    assert not {"consumer", "local"} & consumer_names(report)
    assert report.scope.unresolved_calls >= 2


def test_cycles_are_bounded_and_paths_do_not_mix_snapshots(repository):
    base = repository.commit(
        {
            "cycle.py": "def a():\n    return b()\ndef b():\n    return a()\ndef entry():\n    return a()\n"
        },
        "base",
    )
    repository.commit(
        {
            "cycle.py": "def a():\n    return b() + 1\ndef b():\n    return a()\ndef entry():\n    return a()\n"
        },
        "target",
    )
    report = investigate(repository, base)
    assert {"b", "entry"} <= consumer_names(report)
    assert len(report.impact_paths) < 10
    assert verify_report(report) == []


def test_rename_correspondence_preserves_both_locations(repository):
    base = repository.commit(
        {
            "old.py": "def f():\n    return 1\n",
            "app.py": "from old import f\ndef consumer():\n    return f()\n",
        },
        "base",
    )
    (repository.path / "old.py").rename(repository.path / "new.py")
    repository.commit({}, "rename")
    report = investigate(repository, base)
    assert any(
        file.status == "renamed" and file.old_path == "old.py" and file.new_path == "new.py"
        for file in report.changed_files
    )
    assert any(change.change_kind == "renamed" for change in report.changed_symbols)
    assert {item.path for item in report.evidence if item.kind == "changed_definition"} >= {
        "old.py",
        "new.py",
    }


def test_nested_and_duplicate_names_not_collapsed(repository):
    base = repository.commit(
        {
            "nested.py": "def outer():\n    def f():\n        return 1\n    return f()\ndef f():\n    return 9\ndef f():\n    return 10\n"
        },
        "base",
    )
    repository.commit(
        {
            "nested.py": "def outer():\n    def f():\n        return 2\n    return f()\ndef f():\n    return 9\ndef f():\n    return 10\n"
        },
        "target",
    )
    report = investigate(repository, base)
    assert "outer" in consumer_names(report)
    assert len([symbol for symbol in report.symbols if symbol.qualified_name == "f"]) == 4
    assert len({symbol.id for symbol in report.symbols}) == len(report.symbols)


def test_dynamic_dispatch_stays_unresolved(repository):
    base = repository.commit(
        {
            "lib.py": "def f():\n    return 1\ndef consumer(obj, name):\n    return getattr(obj, name)()\n"
        },
        "base",
    )
    repository.commit(
        {
            "lib.py": "def f():\n    return 2\ndef consumer(obj, name):\n    return getattr(obj, name)()\n"
        },
        "target",
    )
    report = investigate(repository, base)
    assert "consumer" not in consumer_names(report)
    assert any(
        edge.target_name == "getattr(obj, name)" and edge.resolution == "unresolved"
        for edge in report.relationships
    )


def test_parse_errors_preserve_other_valid_modules(repository):
    base = repository.commit(
        {"good.py": "def f():\n    return 1\n", "bad.py": "def broken(:\n"}, "base"
    )
    repository.commit({"good.py": "def f():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    assert report.scope.parse_errors
    assert any(symbol.path == "good.py" for symbol in report.symbols)
    assert any("unsupported" in limitation for limitation in report.limitations)


def test_unicode_and_newline_filename_evidence(repository):
    unusual = "naïve\nfile.py"
    base = repository.commit({unusual: "def café():\n    return '☕'\n"}, "base")
    repository.commit({unusual: "def café():\n    return '茶'\n"}, "target")
    report = investigate(repository, base)
    assert any(symbol.qualified_name == "café" for symbol in report.symbols)
    assert verify_report(report, repository.path) == []


def test_empty_diff_and_comments_only_are_not_behavior_changes(repository):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    report = investigate(repository, base)
    assert not report.changed_files and not report.changed_symbols and not report.findings
    repository.commit({"lib.py": "# explanation\ndef f():\n    return 1  # unchanged\n"}, "comment")
    report = investigate(repository, base)
    assert report.changed_files and not report.changed_symbols and not report.findings


def test_discovery_does_not_execute_repository_or_git_helpers(repository, tmp_path):
    trap = tmp_path / "EXECUTED"
    base = repository.commit(
        {
            "lib.py": "def f():\n    return 1\n",
            "tests/conftest.py": f"from pathlib import Path\nPath({str(trap)!r}).touch()\nraise RuntimeError('must not import')\n",
            "tests/test_lib.py": "from lib import f\ndef test_lib():\n    assert f() == 1\n",
        },
        "base",
    )
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    repository.git("config", "diff.external", f"touch {trap}")
    repository.git("config", "core.fsmonitor", f"touch {trap}")
    repository.git("config", "diff.trap.textconv", f"touch {trap}")
    (repository.path / ".gitattributes").write_text("*.py diff=trap\n")
    report = investigate(repository, base)
    assert not trap.exists()
    assert report.tests


def test_file_size_symlink_and_traversal_limits(repository, tmp_path):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    (repository.path / "linked.py").symlink_to(tmp_path / "outside.py")
    repository.commit({"large.py": "#" * 3000, "lib.py": "def f():\n    return 2\n"}, "target")
    report = investigate(repository, base, limits=AnalysisLimits(max_file_bytes=1024))
    assert any("symlink" in value for value in report.scope.skipped_files)
    assert any("file byte limit" in value for value in report.scope.skipped_files)
    tools = RepositoryTools(report)
    snapshot_id = next(item.id for item in report.snapshots if item.label == "target")
    assert tools.get_file_context(snapshot_id, "../../etc/passwd").error
    assert tools.get_file_context("untrusted-snapshot", "lib.py").error
    assert tools.run_targeted_tests().error == "execution_disabled"


def test_depth_limit_is_explicit(repository):
    base = repository.commit(
        {
            "lib.py": "def f():\n    return 1\ndef a():\n    return f()\ndef b():\n    return a()\ndef c():\n    return b()\n"
        },
        "base",
    )
    repository.commit(
        {
            "lib.py": "def f():\n    return 2\ndef a():\n    return f()\ndef b():\n    return a()\ndef c():\n    return b()\n"
        },
        "target",
    )
    report = investigate(repository, base, limits=AnalysisLimits(max_depth=1))
    assert report.scope.truncated and report.scope.frontier_count > 0
    assert "b" not in consumer_names(report)


def test_evidence_corruption_and_cross_snapshot_path_are_rejected(repository):
    base = repository.commit(
        {"lib.py": "def f():\n    return 1\ndef consumer():\n    return f()\n"}, "base"
    )
    repository.commit(
        {"lib.py": "def f():\n    return 2\ndef consumer():\n    return f()\n"}, "target"
    )
    report = investigate(repository, base)
    assert verify_report(report, repository.path) == []
    report.evidence[0].snippet = "fabricated"
    assert any(
        "hash" in value or "source" in value for value in verify_report(report, repository.path)
    )
    report.evidence[0].snippet_hash = hashlib.sha256(b"fabricated").hexdigest()
    assert any("immutable source" in value for value in verify_report(report, repository.path))


def test_merge_base_mode_and_stable_substantive_output(repository):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    repository.git("checkout", "-b", "feature")
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "feature")
    first = investigate(repository, base, comparison="merge-base")
    second = investigate(repository, base, comparison="merge-base")
    for key in (
        "symbols",
        "relationships",
        "changed_symbols",
        "impact_paths",
        "evidence",
        "findings",
    ):
        assert first.model_dump()[key] == second.model_dump()[key]
    assert first.effective_base_sha == base


def test_safe_provider_free_import_and_revision_validation(repository):
    base = repository.commit({"lib.py": "pass\n"}, "base")
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import henka_analysis; "
            "assert 'langgraph' not in sys.modules; assert 'henka_ai' not in sys.modules",
        ],
        check=True,
        capture_output=True,
    )
    with pytest.raises(AnalysisError):
        investigate(repository, "--help")
    with pytest.raises(AnalysisError):
        investigate(repository, "missing-ref")
    assert investigate(repository, base).base_sha == base


def test_tool_reads_are_pinned_not_mutable_worktree(repository):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    (repository.path / "lib.py").write_text("this mutable worktree must not be read")
    tools = RepositoryTools(report)
    snapshot_id = next(item.id for item in report.snapshots if item.label == "target")
    result = tools.get_file_context(snapshot_id, "lib.py", 1, 2)
    assert "return 2" in result.items[0]["snippet"]
    assert tools.search_repository("return 2").items
    assert not tools.search_repository("mutable worktree").items
    assert verify_report(report, repository.path) == []


def test_module_configuration_reads_and_class_inheritance_are_grounded(repository):
    base = repository.commit(
        {
            "settings.py": "RATE = 2\n",
            "app.py": "from settings import RATE\nimport settings\ndef checkout(value):\n    return RATE * value + settings.RATE\n",
            "classes.py": "class Base:\n    timeout = 1\nclass Child(Base):\n    pass\n",
        },
        "base",
    )
    repository.commit(
        {
            "settings.py": "RATE = 3\n",
            "classes.py": "class Base:\n    timeout = 2\nclass Child(Base):\n    pass\n",
        },
        "target",
    )
    report = investigate(repository, base)
    assert "checkout" in consumer_names(report)
    assert "Child" in consumer_names(report)
    assert any(
        edge.relation == "inherits" and edge.resolution == "resolved_static"
        for edge in report.relationships
    )
    assert any(edge.relation == "references" for edge in report.relationships)
    assert verify_report(report, repository.path) == []


def test_partial_clone_missing_objects_cannot_run_transport_helpers(repository, tmp_path):
    trap = tmp_path / "PROMISOR_EXECUTED"
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    missing = repository.git("rev-parse", "HEAD:lib.py")
    (repository.path / ".git" / "objects" / missing[:2] / missing[2:]).unlink()
    repository.git("config", "extensions.partialClone", "origin")
    repository.git("config", "remote.origin.promisor", "true")
    repository.git("config", "remote.origin.url", f"ext::sh -c 'touch {trap}'")
    repository.git("config", "protocol.ext.allow", "always")
    with pytest.raises(AnalysisError):
        investigate(repository, base)
    assert not trap.exists()


def test_parser_depth_limit_is_reported(repository):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    repository.commit(
        {
            "large.py": "value = " + "+".join("1" for _ in range(200)) + "\n",
            "lib.py": "def f():\n    return 2\n",
        },
        "target",
    )
    report = investigate(repository, base)
    assert any("AST node/depth limit" in value for value in report.scope.parse_errors)
    assert any(symbol.qualified_name == "f" for symbol in report.symbols)


def test_multiple_calls_on_same_line_keep_unique_relationship_ids(repository):
    base = repository.commit(
        {"lib.py": "def f():\n    return 1\ndef consumer():\n    return f() + f()\n"}, "base"
    )
    repository.commit(
        {"lib.py": "def f():\n    return 2\ndef consumer():\n    return f() + f()\n"}, "target"
    )
    report = investigate(repository, base)
    target_id = next(item.id for item in report.snapshots if item.label == "target")
    calls = [
        edge
        for edge in report.relationships
        if edge.snapshot_id == target_id and edge.relation == "calls"
    ]
    assert len(calls) == 2 and len({edge.id for edge in calls}) == 2
    assert verify_report(report, repository.path) == []


def test_exception_and_match_capture_shadow_imported_names(repository):
    base = repository.commit(
        {
            "lib.py": "def f():\n    return 1\n",
            "app.py": "from lib import f\ndef handle():\n    try:\n        raise ValueError()\n    except ValueError as f:\n        return f()\ndef match_value(value):\n    match value:\n        case f:\n            return f()\n",
        },
        "base",
    )
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    assert not {"handle", "match_value"} & consumer_names(report)


def test_local_definition_after_call_is_not_assumed_available(repository):
    base = repository.commit(
        {
            "lib.py": "def outer():\n    result = late()\n    def late():\n        return 1\n    return result\n"
        },
        "base",
    )
    repository.commit(
        {
            "lib.py": "def outer():\n    result = late()\n    def late():\n        return 2\n    return result\n"
        },
        "target",
    )
    report = investigate(repository, base)
    assert all(
        edge.resolution == "unresolved"
        for edge in report.relationships
        if edge.target_name == "late" and edge.relation == "calls"
    )


def test_observed_monkeypatch_downgrades_static_call_target(repository):
    base = repository.commit(
        {
            "lib.py": "def f():\n    return 1\n",
            "app.py": "import lib\nlib.f = lambda: 7\ndef consumer():\n    return lib.f()\n",
        },
        "base",
    )
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    calls = [
        edge
        for edge in report.relationships
        if edge.target_name == "lib.f" and edge.relation == "calls"
    ]
    assert calls and all(edge.resolution == "candidate" for edge in calls)
    assert all(finding.status != "confirmed" for finding in report.findings)
    assert any("attribute rebinding" in edge.resolution_method for edge in calls)


def test_self_dispatch_is_candidate_while_explicit_local_construction_resolves(repository):
    base = repository.commit(
        {
            "lib.py": "class C:\n    def f(self):\n        return 1\n    def caller(self):\n        return self.f()\ndef direct():\n    item = C()\n    return item.f()\n"
        },
        "base",
    )
    repository.commit(
        {
            "lib.py": "class C:\n    def f(self):\n        return 2\n    def caller(self):\n        return self.f()\ndef direct():\n    item = C()\n    return item.f()\n"
        },
        "target",
    )
    report = investigate(repository, base)
    assert all(
        edge.resolution == "candidate"
        for edge in report.relationships
        if edge.target_name == "self.f"
    )
    assert all(
        edge.resolution == "resolved_static"
        for edge in report.relationships
        if edge.target_name == "item.f"
    )
    assert report.scope.candidate_calls > 0


def test_source_verifier_rejects_empty_fabricated_out_of_bounds_excerpt(repository):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    repository.commit({"lib.py": "def f():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    item = report.evidence[0]
    item.start_line = item.end_line = 999999
    item.snippet = ""
    item.snippet_hash = hashlib.sha256(b"").hexdigest()
    assert any(
        "outside its immutable blob" in error for error in verify_report(report, repository.path)
    )


def test_evidence_budget_returns_explicit_partial_scope_without_uncitable_claims(
    repository, monkeypatch
):
    from henka_analysis.evidence.ledger import EvidenceLedger

    base = repository.commit(
        {"lib.py": "def f():\n    return 1\ndef consumer():\n    return f()\n"}, "base"
    )
    repository.commit(
        {"lib.py": "def f():\n    return 2\ndef consumer():\n    return f()\n"}, "target"
    )
    monkeypatch.setattr(EvidenceLedger, "MAX_BYTES", 1)
    report = investigate(repository, base)
    assert report.scope.truncated
    assert any("evidence ledger byte limit" in reason for reason in report.scope.stop_reasons)
    assert not report.findings
    assert verify_report(report, repository.path) == []


def test_long_lines_are_excluded_instead_of_amplifying_evidence(repository):
    base = repository.commit({"lib.py": "def f():\n    return 1\n"}, "base")
    repository.commit(
        {"long.py": "value = '" + "x" * 20000 + "'\n", "lib.py": "def f():\n    return 2\n"},
        "target",
    )
    report = investigate(repository, base)
    assert any("source line byte limit" in message for message in report.scope.skipped_files)
    assert report.scope.truncated
    assert report.changed_symbols


def test_snapshot_export_preserves_all_tracked_bytes_without_attributes_or_links(
    repository, tmp_path
):
    from henka_analysis.snapshots.git import GitRepository

    base = repository.commit(
        {
            "lib.py": "value = 1\n",
            "data/fixture.csv": "name,value\n雪,2\n",
            "config/settings.json": '{"enabled":true}\n',
            ".gitattributes": "data/fixture.csv export-ignore\n",
        },
        "base",
    )
    (repository.path / "data" / "untrusted-link").symlink_to("/etc/passwd")
    target = repository.commit({"lib.py": "value = 2\n"}, "target")
    (repository.path / "data" / "fixture.csv").write_text("mutable bytes must not export")
    destination = tmp_path / "export"
    manifest = GitRepository(repository.path).export_snapshot(target, destination)
    assert (destination / "data" / "fixture.csv").read_text() == "name,value\n雪,2\n"
    assert (destination / "config" / "settings.json").read_bytes() == b'{"enabled":true}\n'
    assert not (destination / "data" / "untrusted-link").exists()
    assert manifest["commit_sha"] == target and manifest["skipped"]
    assert (destination / "data" / "fixture.csv").stat().st_mode & 0o777 == 0o444
    assert (destination / "data").stat().st_mode & 0o777 == 0o755
    assert not (destination / ".git").exists()
    with pytest.raises(AnalysisError, match="empty managed"):
        GitRepository(repository.path).export_snapshot(base, destination)


def test_snapshot_export_size_limit_fails_before_writing(repository, tmp_path):
    from henka_analysis.snapshots.git import GitRepository

    target = repository.commit({"data.bin": "x" * 2000}, "base")
    destination = tmp_path / "export"
    with pytest.raises(AnalysisError, match="limit"):
        GitRepository(repository.path).export_snapshot(target, destination, max_total_bytes=1000)
    assert not any(destination.iterdir())


def test_parse_failure_is_not_reinterpreted_as_definition_addition(repository):
    base = repository.commit({"lib.py": "def broken(:\n"}, "base")
    repository.commit({"lib.py": "def fixed():\n    return 2\n"}, "target")
    report = investigate(repository, base)
    assert report.scope.parse_errors and report.changed_files
    assert not report.changed_symbols


def test_inheritance_evidence_cites_class_header_not_decorator(repository):
    base = repository.commit(
        {
            "lib.py": "def decorate(cls):\n    return cls\nclass Base:\n    timeout = 1\n@decorate\nclass Child(Base):\n    pass\n"
        },
        "base",
    )
    repository.commit(
        {
            "lib.py": "def decorate(cls):\n    return cls\nclass Base:\n    timeout = 2\n@decorate\nclass Child(Base):\n    pass\n"
        },
        "target",
    )
    report = investigate(repository, base)
    evidence = {item.id: item for item in report.evidence}
    inheritance = [edge for edge in report.relationships if edge.relation == "inherits"]
    assert inheritance
    assert all(
        "class Child(Base):" in evidence[edge.evidence_ids[0]].snippet for edge in inheritance
    )


def test_git_safe_directory_is_scoped_to_selected_canonical_repository(repository):
    from henka_analysis.snapshots.git import GitRepository

    repository.commit({"lib.py": "value = 1\n"}, "base")
    reader = GitRepository(repository.path)
    assert f"safe.directory={repository.path.resolve()}" in reader._prefix
    assert "safe.directory=*" not in reader._prefix


def test_publication_rejects_overstated_ai_risk_and_untrusted_redaction(repository):
    from henka_contracts import FindingStatus

    base = repository.commit(
        {"lib.py": "def f():\n    return 1\ndef consumer():\n    return f()\n"}, "base"
    )
    repository.commit(
        {"lib.py": "def f():\n    return 2\ndef consumer():\n    return f()\n"}, "target"
    )
    report = investigate(repository, base)
    scored = next(item for item in report.findings if item.risk_score is not None)
    scored.risk_band = "critical"
    assert any("risk band" in value for value in verify_report(report))
    scored.risk_band = "moderate"
    scored.source = "ai"
    scored.status = FindingStatus.CONFIRMED
    assert any("solely by AI" in value for value in verify_report(report))
    report.evidence[0].redacted = True
    assert any(
        "trusted transformation" in value for value in verify_report(report, repository.path)
    )
    scored.impact = None
    scored.risk_score = None
    assert any("risk band" in value for value in verify_report(report))
