"""Check actual isolation against a disposable fixture and a pinned local image."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from henka_backend.application.sandbox import run_targeted_tests

SOURCE = """import os
import socket
from pathlib import Path
import pytest

def test_identity_and_credentials():
    assert os.getuid() == 65534
    assert "HENKA_API_TOKEN" not in os.environ
    assert "OPENAI_API_KEY" not in os.environ
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert not Path("/var/run/docker.sock").exists()

def test_source_is_read_only():
    with pytest.raises(OSError):
        Path(__file__).write_text("replacement")
    temporary = Path("/tmp/scratch.txt")
    temporary.write_text("scratch is writable")
    assert temporary.read_text() == "scratch is writable"

def test_network_is_disabled():
    with socket.socket() as connection:
        connection.settimeout(0.2)
        with pytest.raises(OSError):
            connection.connect(("1.1.1.1", 443))

def test_resource_caps():
    cgroup = Path("/sys/fs/cgroup")
    if (cgroup / "memory.max").exists():
        assert int((cgroup / "memory.max").read_text()) <= 512 * 1024 * 1024
        assert int((cgroup / "pids.max").read_text()) <= 64
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Immutable local sha256 image ID")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="henka-isolation-check-") as temporary:
        repo = Path(temporary) / "fixture"
        repo.mkdir()
        (repo / "test_isolation.py").write_text(SOURCE)
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "HENKA Test",
            "GIT_AUTHOR_EMAIL": "fixture@henka.invalid",
            "GIT_COMMITTER_NAME": "HENKA Test",
            "GIT_COMMITTER_EMAIL": "fixture@henka.invalid",
        }
        for arguments in (
            ["init", "-b", "main"],
            ["add", "test_isolation.py"],
            ["commit", "-m", "Isolation fixture"],
        ):
            subprocess.run(
                ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", *arguments],
                env=environment,
                check=True,
                capture_output=True,
                timeout=10,
            )
        result = run_targeted_tests(
            repo, "HEAD", image=args.image, selectors=["test_isolation.py"], timeout_seconds=30
        )
        print(
            json.dumps(
                {
                    "status": result.status,
                    "tests_collected": result.tests_collected,
                    "tests_executed": result.tests_executed,
                    "duration_seconds": result.duration_seconds,
                },
                indent=2,
            )
        )
        if result.status != "passed" or result.tests_executed != 4:
            print(result.output)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
