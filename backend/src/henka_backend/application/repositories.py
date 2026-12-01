from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from henka_backend.application.errors import ApplicationError
from henka_backend.bootstrap.settings import Settings


def registered_path(value: str, settings: Settings) -> Path:
    try:
        path = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ApplicationError(
            "invalid_repository", "Repository path is not an accessible directory"
        ) from exc
    if not path.is_dir() or not any(
        path.is_relative_to(root.resolve()) for root in settings.repository_roots
    ):
        raise ApplicationError(
            "repository_not_allowed", "Repository must be inside a configured repository root", 403
        )
    git(path, "rev-parse", "--git-dir")
    return path


def git(path: Path, *args: str, timeout: float = 15) -> str:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "cat",
        "LC_ALL": "C",
    }
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                f"safe.directory={path}",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "credential.helper=",
                "-c",
                "protocol.allow=never",
                "-C",
                str(path),
                *args,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ApplicationError(
            "git_unavailable", "Git command failed or exceeded its deadline", 422
        ) from exc
    if result.returncode:
        raise ApplicationError(
            "invalid_revision",
            "Repository or revision is unavailable; ensure all required objects exist locally",
            422,
        )
    if len(result.stdout) > 2_000_000:
        raise ApplicationError(
            "git_output_limit", "Git metadata exceeded the configured limit", 422
        )
    return result.stdout.strip()


def resolve_revision(path: Path, ref: str) -> str:
    if not ref or ref.startswith("-") or any(c in ref for c in ("\x00", "\n", "\r")):
        raise ApplicationError("invalid_revision", "Revision must be a valid commit reference", 422)
    sha = git(path, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise ApplicationError("invalid_revision", "Revision did not resolve to a commit", 422)
    return sha
