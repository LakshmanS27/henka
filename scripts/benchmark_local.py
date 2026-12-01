"""Measure a declared synthetic Python repository without executing its source."""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import subprocess
import tempfile
import time
from pathlib import Path

from henka_analysis import analyze, verify_report
from henka_contracts import AnalysisLimits, AnalysisRequest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=200)
    parser.add_argument("--functions", type=int, default=5)
    parser.add_argument("--output", type=Path, default=Path("artifacts/performance.json"))
    args = parser.parse_args()
    if not 2 <= args.files <= 2000 or not 1 <= args.functions <= 20:
        parser.error("files must be 2–2000; functions must be 1–20")
    with tempfile.TemporaryDirectory(prefix="henka-performance-") as temporary:
        root = Path(temporary)
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "HENKA Benchmark",
            "GIT_AUTHOR_EMAIL": "benchmark@henka.invalid",
            "GIT_COMMITTER_NAME": "HENKA Benchmark",
            "GIT_COMMITTER_EMAIL": "benchmark@henka.invalid",
        }

        def git(*arguments: str) -> None:
            subprocess.run(
                ["git", "-C", str(root), "-c", "core.hooksPath=/dev/null", *arguments],
                env=environment,
                check=True,
                capture_output=True,
                timeout=30,
            )

        git("init", "-b", "main")
        shared = root / "shared.py"
        shared.write_text("def transform(value):\n    return value * 2\n")
        for index in range(args.files - 1):
            code = "from shared import transform\n\n" + "\n".join(
                f"def consume_{index}_{function}(value):\n    return transform(value) + {function}\n"
                for function in range(args.functions)
            )
            (root / f"consumer_{index:04}.py").write_text(code)
        source_lines = sum(len(path.read_text().splitlines()) for path in root.glob("*.py"))
        git("add", "--all")
        git("commit", "-m", "Synthetic base")
        git("checkout", "-b", "change")
        shared.write_text("def transform(value):\n    return {'value': value * 2}\n")
        git("add", "--all")
        git("commit", "-m", "Change shared return contract")
        started = time.monotonic()
        report = analyze(
            AnalysisRequest(
                repo=str(root),
                base="main",
                target="change",
                limits=AnalysisLimits(max_nodes=10000, max_edges=50000, max_consumers=1000),
            )
        )
        seconds = time.monotonic() - started
        errors = verify_report(report, root)
        result = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "files_per_snapshot": args.files,
            "functions_per_consumer": args.functions,
            "source_lines_per_snapshot": source_lines,
            "duration_seconds": round(seconds, 4),
            "parent_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "child_peak_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
            "syntax_cache_hits": report.metadata.get("syntax_cache_hits"),
            "logical_consumers": report.metadata.get("logical_consumer_count"),
            "symbols": len(report.symbols),
            "relationships": len(report.relationships),
            "evidence": len(report.evidence),
            "truncated": report.scope.truncated,
            "stop_reasons": report.scope.stop_reasons,
            "evidence_errors": errors,
            "measurement_scope": "Native single synthetic run; parent/child peak RSS are separate high-water marks, not aggregate or production throughput.",
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
        if errors:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
