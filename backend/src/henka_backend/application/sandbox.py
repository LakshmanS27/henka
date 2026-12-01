"""Explicit, optional Docker execution of a pinned snapshot.

This runner is for a trusted local deployment. It is deliberately unavailable to
LLM tools and the default analysis path. Hosted hostile execution needs stronger
isolation than ordinary Docker containers.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

_PYTEST_BOOTSTRAP = """import json, os, sys
try:
    import pytest
except ImportError:
    print('Pinned sandbox image does not contain an available pytest installation.', file=sys.stderr)
    raise SystemExit(70)
sys.path.insert(0, os.getcwd())
class EvidencePlugin:
    def __init__(self):
        self.collected = 0
        self.executed = 0
        self.call_failures = 0
        self.setup_failures = 0
    def pytest_collection_finish(self, session):
        self.collected = len(session.items)
    def pytest_runtest_logreport(self, report):
        if report.when == 'call':
            self.executed += 1
            self.call_failures += int(report.failed)
        elif report.failed:
            self.setup_failures += 1
plugin = EvidencePlugin()
code = pytest.main(sys.argv[1:], plugins=[plugin])
print('__HENKA_EXECUTION__' + json.dumps(vars(plugin)), flush=True)
raise SystemExit(code)
"""


class ExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    commit_sha: str
    image: str
    command: list[str]
    status: Literal[
        "passed", "failed", "collection_completed", "setup_failed", "timed_out", "cancelled"
    ]
    exit_code: int | None = None
    tests_collected: int | None = None
    tests_executed: int | None = None
    output: str = ""
    output_truncated: bool = False
    duration_seconds: float = 0
    source_manifest: dict = Field(default_factory=dict)
    limitations: list[str] = Field(
        default_factory=lambda: [
            "Container isolation is intended for a trusted local deployment; test success does not prove assertion quality."
        ]
    )


def _selector(value: str) -> str:
    if (
        len(value) > 512
        or not re.fullmatch(r"[A-Za-z0-9_./:\[\]-]+", value)
        or value.startswith("-")
    ):
        raise ValueError("Test selectors must be relative pytest paths/node IDs")
    path = PurePosixPath(value.split("::", 1)[0])
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Test selectors must stay inside the snapshot")
    return value


def docker_command(*args: str, timeout: float = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], check=False, capture_output=True, text=True, timeout=timeout
    )


def run_targeted_tests(
    repo: Path,
    target: str,
    *,
    image: str,
    selectors: list[str],
    collect_only: bool = False,
    timeout_seconds: float = 60,
    cancelled: Callable[[], bool] | None = None,
) -> ExecutionResult:
    from henka_analysis.snapshots.git import GitRepository

    if not re.fullmatch(r"(?:[A-Za-z0-9_./:-]+@)?sha256:[0-9a-f]{64}", image):
        raise ValueError("Sandbox image must be pinned by its local sha256 ID or registry digest")
    if not 1 <= timeout_seconds <= 600:
        raise ValueError("Sandbox timeout must be between one and 600 seconds")
    if not selectors or len(selectors) > 30:
        raise ValueError("Select between one and 30 test paths/node IDs")
    selectors = [_selector(value) for value in selectors]
    command = [
        "python",
        "-I",
        "-B",
        "-c",
        _PYTEST_BOOTSTRAP,
        "-p",
        "no:cacheprovider",
        "-o",
        "addopts=",
        *(["--collect-only"] if collect_only else []),
        *selectors,
    ]
    started, execution_id = time.monotonic(), str(uuid4())
    reader = GitRepository(repo, timeout=30)
    sha = reader.resolve(target)
    result = ExecutionResult(
        id=execution_id, commit_sha=sha, image=image, command=command, status="setup_failed"
    )
    container_id: str | None = None
    container_name = f"henka-{execution_id}"
    with tempfile.TemporaryDirectory(prefix="henka-execution-") as directory:
        source = Path(directory) / "source"
        source.mkdir(mode=0o755)
        result.source_manifest = reader.export_snapshot(sha, source)
        if result.source_manifest.get("skipped"):
            result.limitations.append(
                "The execution snapshot excludes entries listed in source_manifest.skipped; results apply to the exported subset."
            )
        try:
            created = docker_command(
                "create",
                "--pull=never",
                "--name",
                container_name,
                "--network=none",
                "--read-only",
                "--user=65534:65534",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pids-limit=64",
                "--memory=512m",
                "--memory-swap=512m",
                "--cpus=1",
                "--ulimit",
                "nofile=256:256",
                "--log-driver=local",
                "--log-opt",
                "max-size=1m",
                "--log-opt",
                "max-file=1",
                "--log-opt",
                "compress=false",
                "--tmpfs",
                "/tmp:rw,nosuid,noexec,size=64m,mode=1777",
                "--mount",
                f"type=bind,source={source},target=/workspace,readonly",
                "--workdir=/workspace",
                "--env",
                "PYTHONDONTWRITEBYTECODE=1",
                "--env",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
                "--env",
                "PYTEST_ADDOPTS=",
                "--entrypoint=",
                image,
                *command,
            )
            if created.returncode or not re.fullmatch(r"[0-9a-f]{64}", created.stdout.strip()):
                result.output = "Unable to create the sandbox. Ensure Docker and the pinned prebuilt image are available."
                return result
            container_id = created.stdout.strip()
            if docker_command("start", container_id).returncode:
                result.output = "Sandbox could not be started."
                return result
            deadline = started + timeout_seconds
            while True:
                if cancelled and cancelled():
                    result.status = "cancelled"
                    break
                if time.monotonic() >= deadline:
                    result.status = "timed_out"
                    break
                state = docker_command("inspect", "--format", "{{json .State}}", container_id)
                if state.returncode:
                    result.output = "Unable to inspect sandbox state."
                    break
                metadata = json.loads(state.stdout)
                if not metadata.get("Running"):
                    result.exit_code = int(metadata.get("ExitCode", 1))
                    if result.exit_code == 0:
                        result.status = "collection_completed" if collect_only else "passed"
                    elif result.exit_code == 1:
                        result.status = "failed"
                    else:
                        result.status = "setup_failed"
                    break
                time.sleep(0.25)
            if result.status in {"timed_out", "cancelled"}:
                docker_command("kill", container_id, timeout=10)
            logs = docker_command("logs", "--tail", "2000", container_id)
            output = logs.stdout + logs.stderr
            result.output, result.output_truncated = output[:1_000_000], len(output) > 1_000_000
            markers = [
                line.removeprefix("__HENKA_EXECUTION__")
                for line in output.splitlines()
                if line.startswith("__HENKA_EXECUTION__")
            ]
            if markers:
                counts = json.loads(markers[-1])
                result.tests_collected = max(0, int(counts["collected"]))
                result.tests_executed = max(0, int(counts["executed"]))
                if not collect_only and result.status == "passed" and result.tests_executed == 0:
                    result.status = "setup_failed"
                    result.limitations.append("No test function execution was observed.")
                if result.status == "failed" and int(counts["call_failures"]) == 0:
                    result.status = "setup_failed"
                if int(counts["setup_failures"]):
                    result.limitations.append(
                        "One or more test setup/teardown phases failed; validation is incomplete."
                    )
            elif result.status in {"passed", "collection_completed", "failed"}:
                result.status = "setup_failed"
                result.limitations.append(
                    "Runner did not produce test collection/execution evidence."
                )
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
            result.status = "setup_failed"
            result.output = (
                "Sandbox operation failed; no application-regression conclusion is available."
            )
        finally:
            cleanup_target = container_id or container_name
            try:
                cleaned = docker_command("rm", "--force", cleanup_target, timeout=10)
                if container_id and cleaned.returncode:
                    result.limitations.append(
                        f"Sandbox cleanup failed; remove container {cleanup_target} manually."
                    )
            except (OSError, subprocess.TimeoutExpired):
                result.limitations.append(
                    f"Sandbox cleanup could not be verified; check container {cleanup_target} manually."
                )
            result.duration_seconds = time.monotonic() - started
    return result
