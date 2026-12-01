from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


class FixtureRepository:
    def __init__(self, path: Path):
        self.path = path
        path.mkdir()
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "HENKA Fixture")
        self.git("config", "user.email", "fixture@example.invalid")

    def git(self, *args: str) -> str:
        env = {
            **os.environ,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+00:00",
            "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+00:00",
        }
        return subprocess.run(
            ["git", "-C", str(self.path), *args],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def write(self, files: dict[str, str]) -> None:
        for name, source in files.items():
            path = self.path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source)

    def commit(self, files: dict[str, str], name: str) -> str:
        self.write(files)
        self.git("add", "--all")
        self.git("commit", "--allow-empty", "-m", name)
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path: Path) -> FixtureRepository:
    return FixtureRepository(tmp_path / "fixture")
