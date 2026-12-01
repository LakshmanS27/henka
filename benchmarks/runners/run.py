"""Run controlled scenarios with matched deterministic evidence and optional AI."""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import tempfile
import time
from pathlib import Path

from henka_analysis import analyze, verify_report
from henka_contracts import AnalysisRequest

from benchmarks.fixtures.scenarios import Scenario, build_scenario, scenarios


def _measure(
    case: Scenario,
    repo: Path,
    base: str,
    target: str,
    *,
    mode: str,
    profile: str | None,
    repeat: int,
    report_directory: Path,
) -> dict:
    started = time.monotonic()
    try:
        report = analyze(AnalysisRequest(repo=str(repo), base=base, target=target))
        if mode != "deterministic":
            from henka_ai import enhance_report

            report = asyncio.run(
                enhance_report(
                    report, profile=profile, mode="single" if mode == "single-agent" else "multi"
                )
            )
        index = {item.id: item for item in report.symbols}
        actual = {
            f"{index[path.consumer_symbol_id].path}:{index[path.consumer_symbol_id].qualified_name}"
            for path in report.impact_paths
            if index[path.consumer_symbol_id].kind != "module"
        }
        expected = set(case.expected_consumers)
        correct = len(actual & expected)
        precision = correct / len(actual) if actual else (1.0 if not expected else 0.0)
        recall = correct / len(expected) if expected else 1.0
        actual_tests = {f"{item.path}:{item.name}" for item in report.tests}
        actual_categories = {item.category for item in report.findings}
        errors = verify_report(report, repo)
        complete = mode == "deterministic" or report.metadata.get("ai", {}).get("complete", False)
        artifact = report_directory / f"{case.id}-{repeat:02}.json"
        artifact.write_text(report.model_dump_json(indent=2) + "\n")
        return {
            "scenario": case.id,
            "family": case.family,
            "split": case.split,
            "repeat": repeat,
            "precision": precision,
            "recall": recall if complete else 0.0,
            "structural_recall": recall,
            "expected_consumers": sorted(expected),
            "actual_consumers": sorted(actual),
            "expected_tests": case.expected_tests,
            "actual_tests": sorted(actual_tests),
            "expected_categories": case.expected_categories,
            "actual_categories": sorted(actual_categories),
            "test_expectations_met": set(case.expected_tests) <= actual_tests,
            "finding_expectations_met": set(case.expected_categories) <= actual_categories,
            "evidence_errors": errors,
            "benign_false_positive_findings": sum(
                item.status in ("supported-risk", "confirmed") for item in report.findings
            )
            if case.benign
            else None,
            "unresolved_expected": case.unresolved_expected,
            "unresolved_observed": report.scope.unresolved_calls > 0,
            "truncated": report.scope.truncated,
            "duration_seconds": round(time.monotonic() - started, 4),
            "status": "completed" if complete else "partial",
            "report_artifact": str(artifact),
            "usage": [item.model_dump(mode="json") for item in report.usage],
            "ai_metadata": report.metadata.get("ai"),
            "substantive_claim_support": "human-review-required",
        }
    except Exception as exc:
        # Failed requested analysis remains in the denominator, rather than being
        # removed to inflate apparent quality.
        return {
            "scenario": case.id,
            "family": case.family,
            "split": case.split,
            "repeat": repeat,
            "precision": 0.0,
            "recall": 0.0,
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
            "duration_seconds": round(time.monotonic() - started, 4),
        }


def run(
    output: Path,
    *,
    split: str = "development",
    mode: str = "deterministic",
    profile: str | None = None,
    repeats: int | None = None,
) -> dict:
    cases = [case for case in scenarios() if split == "all" or case.split == split]
    repeats = repeats if repeats is not None else (1 if mode == "deterministic" else 3)
    if mode not in ("deterministic", "single-agent", "multi-agent") or not 1 <= repeats <= 10:
        raise ValueError("Invalid benchmark strategy or repetition count")
    report_directory = output.parent / f"{output.stem}-reports"
    report_directory.mkdir(parents=True, exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory(prefix="henka-benchmark-") as temporary:
        for case in cases:
            repo, base, target = build_scenario(case, Path(temporary))
            for repeat in range(1, repeats + 1):
                results.append(
                    _measure(
                        case,
                        repo,
                        base,
                        target,
                        mode=mode,
                        profile=profile,
                        repeat=repeat,
                        report_directory=report_directory,
                    )
                )
    durations = sorted(item["duration_seconds"] for item in results)
    per_scenario = [
        {
            "scenario": case.id,
            "precision": statistics.mean(
                item["precision"] for item in results if item["scenario"] == case.id
            ),
            "recall": statistics.mean(
                item["recall"] for item in results if item["scenario"] == case.id
            ),
            "recall_stdev": statistics.pstdev(
                item["recall"] for item in results if item["scenario"] == case.id
            ),
        }
        for case in cases
    ]
    summary = {
        "schema_version": "1.0",
        "strategy": mode,
        "provider_profile": profile,
        "split": split,
        "scenario_count": len(cases),
        "run_count": len(results),
        "repeats": repeats,
        "completed": sum(item["status"] == "completed" for item in results),
        "macro_precision": statistics.mean(item["precision"] for item in per_scenario),
        "macro_recall": statistics.mean(item["recall"] for item in per_scenario),
        "median_seconds": statistics.median(durations),
        "p95_seconds": durations[min(len(durations) - 1, int(len(durations) * 0.95))],
        "valid_evidence": all(item.get("evidence_errors") == [] for item in results),
        "scope": "Controlled Python static-resolution cases; structural consumer metrics alone cannot establish AI risk-finding quality or general repository accuracy. Human claim-support review is required.",
        "per_scenario": per_scenario,
        "results": results,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/results/development.json"))
    parser.add_argument(
        "--split", choices=["development", "validation", "holdout", "all"], default="development"
    )
    parser.add_argument(
        "--mode", choices=["deterministic", "single-agent", "multi-agent"], default="deterministic"
    )
    parser.add_argument(
        "--profile",
        help="Configured provider profile; use the same profile in matched strategy comparisons",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        help="Defaults to one deterministic run or three AI runs per scenario",
    )
    args = parser.parse_args()
    result = run(
        args.output, split=args.split, mode=args.mode, profile=args.profile, repeats=args.repeats
    )
    print(
        json.dumps(
            {key: value for key, value in result.items() if key not in ("results", "per_scenario")},
            indent=2,
        )
    )
    if result["completed"] != result["run_count"] or not result["valid_evidence"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
