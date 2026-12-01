"""The deterministic engine runs in a killable process without model credentials."""

from __future__ import annotations

import json
import sys


def main() -> None:
    import resource

    from henka_analysis import analyze
    from henka_contracts import AnalysisRequest

    document = json.loads(sys.stdin.buffer.read(1_000_001))
    request = AnalysisRequest.model_validate(document.get("request", document))
    working_capture = None
    if "working_capture" in document:
        from pathlib import Path

        from henka_backend.persistence.json_blobs import PrivateJSONBlobs

        stored = document["working_capture"]
        working_capture = PrivateJSONBlobs(Path(stored["artifact_root"])).read(stored["reference"])
    # Bound parser recursion, allocation, output, and CPU independently of Git's
    # subprocess timeouts. Limits affect this child, never the API/queue worker.
    resource.setrlimit(resource.RLIMIT_AS, (2_000_000_000, 2_000_000_000))
    cpu_seconds = int(request.limits.timeout_seconds) + 5
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (100_000_000, 100_000_000))
    result = analyze(
        request, working_capture=working_capture, parse_cache=document.get("parse_cache_root")
    )
    sys.stdout.write(result.model_dump_json())


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Engine exceptions may include repository text. Retain exception type
        # only across the process boundary; scoped diagnostics belong in reports.
        sys.stderr.write(json.dumps({"error": type(exc).__name__}))
        raise SystemExit(1) from None
