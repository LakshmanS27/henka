from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from henka_backend.bootstrap.settings import Settings
from henka_backend.persistence.database import Database
from henka_backend.persistence.models import Base
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repository"
    repo.mkdir()

    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("init", "-b", "main")
    git("config", "user.email", "fixture@example.test")
    git("config", "user.name", "Fixture")
    (repo / "pricing.py").write_text("def discount(total):\n    return total * 0.05\n")
    (repo / "checkout.py").write_text(
        "from pricing import discount\n\ndef checkout(total):\n    return total - discount(total)\n"
    )
    git("add", ".")
    git("commit", "-m", "base")
    git("checkout", "-b", "change")
    (repo / "pricing.py").write_text("def discount(total):\n    return 5\n")
    git("add", ".")
    git("commit", "-m", "changed return")
    return repo


@pytest.fixture
def database() -> Database:
    # SQLite is a test-only SQLAlchemy adapter; server construction rejects it.
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    db = Database("test-injected-engine", engine=engine)
    yield db
    db.close()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        api_token=SecretStr("fixture-local-token"),
        repository_roots=[tmp_path],
        artifact_root=tmp_path / "artifacts",
    )
