"""Read-only GitHub App authentication and controlled immutable PR ingestion.

Credentials, repository allowlists, and mirror paths are deployment-owned. Neither
API response URLs nor webhook filesystem paths are ever passed to Git. Tokens are
held only in request headers and a private subprocess environment, never argv.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

import httpx

_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.{1,2}\Z)[A-Za-z0-9_.-]{1,100}\Z")
_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_API = "https://api.github.com"
_GIT_HOST = "https://github.com"
_MAX_RESPONSE = 2_000_000


class GitHubAppError(ValueError):
    """Safe operational error: never includes remote bodies or credentials."""


@dataclass(frozen=True)
class GitHubAppSettings:
    app_id: str
    private_key_file: Path
    installations: dict[str, int]
    mirror_root: Path
    timeout_seconds: float = 90
    max_disk_bytes: int = 250_000_000
    api_version: str = "2026-03-10"

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", self.app_id):
            raise GitHubAppError("Invalid GitHub App identity")
        if (
            not 1 <= self.timeout_seconds <= 300
            or not 1_000_000 <= self.max_disk_bytes <= 2_000_000_000
        ):
            raise GitHubAppError("Invalid GitHub ingestion resource limits")
        if not self.installations or any(
            not _REPOSITORY.fullmatch(k) or not isinstance(v, int) or isinstance(v, bool) or v <= 0
            for k, v in self.installations.items()
        ):
            raise GitHubAppError(
                "GitHub installations must map allowed repository names to positive installation IDs"
            )
        if len({name.casefold() for name in self.installations}) != len(self.installations):
            raise GitHubAppError("GitHub repository allowlist contains duplicate identities")

    @classmethod
    def from_env(cls, allowed_repositories: Iterable[str] | None = None) -> GitHubAppSettings:
        try:
            installations = json.loads(os.environ.get("HENKA_GITHUB_INSTALLATIONS", "{}"))
            if not isinstance(installations, dict):
                raise ValueError
            if allowed_repositories is not None:
                allowed = {name.casefold() for name in allowed_repositories}
                installations = {
                    name: value
                    for name, value in installations.items()
                    if name.casefold() in allowed
                }
            return cls(
                app_id=os.environ["HENKA_GITHUB_APP_ID"],
                private_key_file=Path(os.environ["HENKA_GITHUB_APP_PRIVATE_KEY_FILE"]).expanduser(),
                installations=installations,
                mirror_root=Path(
                    os.environ.get("HENKA_GITHUB_MIRROR_ROOT", ".henka/github")
                ).expanduser(),
                timeout_seconds=float(os.environ.get("HENKA_GITHUB_INGEST_TIMEOUT", "90")),
                max_disk_bytes=int(os.environ.get("HENKA_GITHUB_MAX_DISK_BYTES", "250000000")),
            )
        except (KeyError, TypeError, ValueError):
            raise GitHubAppError(
                "GitHub App deployment configuration is incomplete or invalid"
            ) from None


@dataclass(frozen=True)
class PullRequestSnapshot:
    repository: str
    number: int
    base_sha: str
    head_sha: str
    effective_base_sha: str
    mirror_path: Path
    comparison: str = "github-merge-base"


@dataclass(frozen=True)
class PullRequestMetadata:
    repository: str
    number: int
    base_sha: str
    head_sha: str
    effective_base_sha: str
    installation_token: str = field(repr=False)


def discard_snapshot(snapshot: PullRequestSnapshot, settings: GitHubAppSettings) -> None:
    """Remove only this helper's direct child mirror, never arbitrary repository paths."""
    root = settings.mirror_root.resolve()
    supplied = Path(snapshot.mirror_path)
    if supplied.is_symlink():
        raise GitHubAppError("Refusing to discard a symlinked GitHub snapshot")
    path = supplied.resolve()
    digest = hashlib.sha256(snapshot.repository.casefold().encode()).hexdigest()[:12]
    if path.parent != root or not path.name.startswith(f"pr-{digest}-{snapshot.number}-"):
        raise GitHubAppError("Refusing to discard a path outside its controlled GitHub mirror")
    if path.exists():
        if not path.is_dir():
            raise GitHubAppError("Controlled GitHub snapshot is not a directory")
        shutil.rmtree(path)


class GitRunner(Protocol):
    def __call__(
        self,
        command: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        timeout: float,
        max_output_bytes: int,
        max_disk_bytes: int,
    ) -> bytes: ...


def _disk_usage(root: Path, limit: int) -> int:
    total = 0
    for directory, _, names in os.walk(root, followlinks=False):
        for name in names:
            path = Path(directory, name)
            if path.is_symlink():
                raise GitHubAppError("Unexpected symlink in controlled GitHub mirror")
            try:
                total += path.stat().st_size
            except FileNotFoundError:
                continue  # Git can atomically rename a temporary pack between scans.
            if total > limit:
                return total
    return total


def run_git(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    max_output_bytes: int,
    max_disk_bytes: int,
) -> bytes:
    """Bound process time, captured bytes, and fetched objects written to disk."""
    deadline = time.monotonic() + timeout
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    output = bytearray()
    total = 0
    next_disk_check = 0.0
    try:
        with selectors.DefaultSelector() as selector:
            assert process.stdout is not None and process.stderr is not None
            for stream, label in ((process.stdout, "stdout"), (process.stderr, "stderr")):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, label)
            while selector.get_map():
                if time.monotonic() >= deadline:
                    raise GitHubAppError("GitHub Git transfer exceeded its deadline")
                if time.monotonic() >= next_disk_check:
                    if _disk_usage(cwd, max_disk_bytes) > max_disk_bytes:
                        raise GitHubAppError("GitHub Git transfer exceeded its disk budget")
                    next_disk_check = time.monotonic() + 0.1
                for key, _ in selector.select(
                    timeout=min(0.1, max(0, deadline - time.monotonic()))
                ):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    total += len(chunk)
                    if total > max_output_bytes:
                        raise GitHubAppError("GitHub Git transfer exceeded its output budget")
                    if key.data == "stdout":
                        output.extend(chunk)
            process.wait(timeout=max(0.01, deadline - time.monotonic()))
        if process.returncode != 0:
            raise GitHubAppError(
                "GitHub Git transfer failed; credentials and remote output are omitted"
            )
        if _disk_usage(cwd, max_disk_bytes) > max_disk_bytes:
            raise GitHubAppError("GitHub Git transfer exceeded its disk budget")
        return bytes(output)
    except BaseException:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise
    finally:
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()


class GitHubAppClient:
    def __init__(
        self,
        settings: GitHubAppSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        git_runner: GitRunner | None = None,
        now: Callable[[], float] = time.time,
    ):
        self.settings, self.transport, self.git_runner, self.now = (
            settings,
            transport,
            git_runner or run_git,
            now,
        )

    def _repository(self, full_name: str) -> tuple[str, int]:
        if not isinstance(full_name, str) or not _REPOSITORY.fullmatch(full_name):
            raise GitHubAppError("Invalid GitHub repository identity")
        for configured, installation in self.settings.installations.items():
            if configured.casefold() == full_name.casefold():
                return configured, installation
        raise GitHubAppError("GitHub repository is not deployment-authorized")

    def _jwt(self) -> str:
        try:
            import jwt

            if self.settings.private_key_file.stat().st_size > 32_768:
                raise ValueError
            key = self.settings.private_key_file.read_bytes()
            return jwt.encode(
                {
                    "iat": int(self.now()) - 60,
                    "exp": int(self.now()) + 540,
                    "iss": self.settings.app_id,
                },
                key,
                algorithm="RS256",
            )
        except Exception:
            raise GitHubAppError(
                "GitHub App signing requires a valid private key and PyJWT cryptography support"
            ) from None

    async def _request(
        self, method: str, path: str, token: str, *, body: dict | None = None
    ) -> dict:
        try:
            async with (
                httpx.AsyncClient(
                    transport=self.transport,
                    timeout=min(self.settings.timeout_seconds, 30),
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
                asyncio.timeout(min(self.settings.timeout_seconds, 30)),
            ):
                async with client.stream(
                    method,
                    _API + path,
                    json=body,
                    headers={
                        "Authorization": "Bearer " + token,
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": self.settings.api_version,
                    },
                ) as response:
                    if response.status_code not in {200, 201}:
                        raise GitHubAppError(
                            f"GitHub API request failed with HTTP {response.status_code}"
                        )
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > _MAX_RESPONSE:
                            raise GitHubAppError("GitHub API response exceeded its byte limit")
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise ValueError
                    return data
        except (
            httpx.HTTPError,
            json.JSONDecodeError,
            UnicodeDecodeError,
            ValueError,
            TimeoutError,
        ) as error:
            if isinstance(error, GitHubAppError):
                raise
            raise GitHubAppError("GitHub API request failed or returned invalid data") from None

    async def get_pull_request(
        self, full_name: str, number: int, *, expected_head_sha: str | None = None
    ) -> PullRequestMetadata:
        repository, installation = self._repository(full_name)
        if (
            not isinstance(number, int)
            or isinstance(number, bool)
            or not 1 <= number <= 2_147_483_647
        ):
            raise GitHubAppError("Invalid GitHub pull request number")
        if expected_head_sha is not None and not _SHA.fullmatch(expected_head_sha):
            raise GitHubAppError("Invalid expected pull request head SHA")
        response = await self._request(
            "POST",
            f"/app/installations/{installation}/access_tokens",
            self._jwt(),
            body={
                "repositories": [repository.split("/")[1]],
                "permissions": {"contents": "read", "pull_requests": "read"},
            },
        )
        try:
            token = response["token"]
            expiration = datetime.fromisoformat(response["expires_at"].replace("Z", "+00:00"))
            permissions = response.get("permissions", {})
            if (
                not isinstance(token, str)
                or not 1 <= len(token) <= 8192
                or expiration.tzinfo is None
                or expiration.timestamp() <= self.now() + 5
            ):
                raise ValueError
            if not isinstance(permissions, dict) or any(
                value != "read" for value in permissions.values()
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise GitHubAppError(
                "GitHub installation token response is invalid or not read-only"
            ) from None
        pull = await self._request("GET", f"/repos/{repository}/pulls/{number}", token)
        try:
            base, head = pull["base"]["sha"], pull["head"]["sha"]
            if (
                pull["number"] != number
                or pull["base"]["repo"]["full_name"].casefold() != repository.casefold()
            ):
                raise ValueError
            if not _REPOSITORY.fullmatch(pull["head"]["repo"]["full_name"]):
                raise ValueError
            if (
                not isinstance(base, str)
                or not isinstance(head, str)
                or not _SHA.fullmatch(base)
                or not _SHA.fullmatch(head)
            ):
                raise ValueError
            if expected_head_sha and head != expected_head_sha:
                raise GitHubAppError(
                    "Pull request head changed; the stale webhook was not analyzed"
                )
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            if isinstance(error, GitHubAppError):
                raise
            raise GitHubAppError(
                "GitHub pull request metadata has an invalid repository or commit identity"
            ) from None
        comparison = await self._request(
            "GET", f"/repos/{repository}/compare/{base}...{head}?per_page=1", token
        )
        try:
            effective = comparison["merge_base_commit"]["sha"]
            if (
                comparison["base_commit"]["sha"] != base
                or not isinstance(effective, str)
                or not _SHA.fullmatch(effective)
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise GitHubAppError(
                "GitHub comparison response has invalid immutable commit identities"
            ) from None
        return PullRequestMetadata(repository, number, base, head, effective, token)

    async def ingest_pull_request(
        self, full_name: str, number: int, *, expected_head_sha: str | None = None
    ) -> PullRequestSnapshot:
        deadline = time.monotonic() + self.settings.timeout_seconds
        try:
            metadata = await asyncio.wait_for(
                self.get_pull_request(full_name, number, expected_head_sha=expected_head_sha),
                timeout=self.settings.timeout_seconds,
            )
        except TimeoutError:
            raise GitHubAppError("GitHub ingestion API deadline exceeded") from None
        cancelled = threading.Event()
        fetch_task = asyncio.create_task(
            asyncio.to_thread(
                self._fetch,
                metadata,
                timeout=max(0, deadline - time.monotonic()),
                cancelled=cancelled.is_set,
            )
        )
        try:
            return await asyncio.shield(fetch_task)
        except asyncio.CancelledError:
            cancelled.set()
            try:
                snapshot = await asyncio.shield(fetch_task)
            except Exception:
                pass  # _fetch cleans its own partially created mirror.
            else:
                discard_snapshot(snapshot, self.settings)
            raise

    def _fetch(
        self,
        metadata: PullRequestMetadata,
        *,
        timeout: float | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> PullRequestSnapshot:
        git = shutil.which("git")
        if git is None:
            raise GitHubAppError("Git is required for GitHub ingestion")
        root = self.settings.mirror_root.resolve()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        digest = hashlib.sha256(metadata.repository.casefold().encode()).hexdigest()[:12]
        mirror = Path(tempfile.mkdtemp(prefix=f"pr-{digest}-{metadata.number}-", dir=root))
        deadline = time.monotonic() + (
            timeout if timeout is not None else self.settings.timeout_seconds
        )
        try:
            with tempfile.TemporaryDirectory(prefix="henka-github-auth-") as auth_directory:
                askpass = Path(auth_directory, "askpass")
                askpass.write_text(
                    '#!/bin/sh\ncase "$1" in\n*Username*) printf "%s\\n" "x-access-token";;\n*Password*) printf "%s\\n" "$HENKA_GITHUB_TOKEN";;\n*) exit 1;;\nesac\n'
                )
                askpass.chmod(0o700)
                env = {
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "LC_ALL": "C",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_TERMINAL_PROMPT": "0",
                    "GIT_ASKPASS": str(askpass),
                    "HENKA_GITHUB_TOKEN": metadata.installation_token,
                    "GIT_PAGER": "cat",
                    "GIT_NO_REPLACE_OBJECTS": "1",
                    "GIT_NO_LAZY_FETCH": "1",
                    "GIT_ALLOW_PROTOCOL": "https",
                }
                prefix = [
                    git,
                    "--no-pager",
                    "-c",
                    "credential.helper=",
                    "-c",
                    f"core.hooksPath={os.devnull}",
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    "protocol.allow=never",
                    "-c",
                    "protocol.https.allow=always",
                    "-c",
                    "http.followRedirects=false",
                    "-c",
                    "http.sslVerify=true",
                    "-c",
                    "fetch.fsckObjects=true",
                    "-c",
                    "transfer.fsckObjects=true",
                    "-c",
                    "maintenance.auto=false",
                    "-c",
                    "gc.auto=0",
                ]

                def invoke(arguments: list[str]) -> bytes:
                    if cancelled and cancelled():
                        raise GitHubAppError("GitHub ingestion cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise GitHubAppError("GitHub ingestion deadline exceeded")
                    try:
                        result = self.git_runner(
                            [*prefix, *arguments],
                            cwd=mirror,
                            env=env,
                            timeout=remaining,
                            max_output_bytes=1_000_000,
                            max_disk_bytes=self.settings.max_disk_bytes,
                        )
                        if cancelled and cancelled():
                            raise GitHubAppError("GitHub ingestion cancelled")
                        return result
                    except GitHubAppError:
                        raise
                    except Exception:
                        raise GitHubAppError(
                            "GitHub Git operation failed; remote output is omitted"
                        ) from None

                invoke(["init", "--bare", "--template=", str(mirror)])
                invoke(
                    [
                        "--git-dir",
                        str(mirror),
                        "fetch",
                        "--quiet",
                        "--no-tags",
                        "--no-recurse-submodules",
                        "--no-write-fetch-head",
                        "--depth=1",
                        f"{_GIT_HOST}/{metadata.repository}.git",
                        f"{metadata.base_sha}:refs/henka/base",
                        f"{metadata.head_sha}:refs/henka/head",
                        f"{metadata.effective_base_sha}:refs/henka/effective-base",
                    ]
                )
                for ref, expected in (
                    ("base", metadata.base_sha),
                    ("head", metadata.head_sha),
                    ("effective-base", metadata.effective_base_sha),
                ):
                    resolved = invoke(
                        [
                            "--git-dir",
                            str(mirror),
                            "rev-parse",
                            "--verify",
                            f"refs/henka/{ref}^{{commit}}",
                        ]
                    )
                    if resolved.decode("ascii", errors="replace").strip() != expected:
                        raise GitHubAppError(
                            "Fetched GitHub commit did not match its immutable identity"
                        )
                # No remote URL or credentials are persisted in config; only pinned refs remain.
                return PullRequestSnapshot(
                    metadata.repository,
                    metadata.number,
                    metadata.base_sha,
                    metadata.head_sha,
                    metadata.effective_base_sha,
                    mirror,
                )
        except BaseException:
            shutil.rmtree(mirror, ignore_errors=True)
            raise
