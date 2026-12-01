from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from henka_backend.integrations.github_app import (
    GitHubAppClient,
    GitHubAppError,
    GitHubAppSettings,
    PullRequestMetadata,
    PullRequestSnapshot,
    discard_snapshot,
    run_git,
)

BASE, HEAD, MERGE = "a" * 40, "b" * 40, "c" * 40
TOKEN = "ghs_fixture_token_must_not_appear_in_argv"


@pytest.fixture
def app_settings(tmp_path):
    pytest.importorskip("jwt")
    serialization = pytest.importorskip("cryptography.hazmat.primitives.serialization")
    rsa = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_key = tmp_path / "app.pem"
    private_key.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return GitHubAppSettings(
        app_id="123",
        private_key_file=private_key,
        installations={"Example/project": 456},
        mirror_root=tmp_path / "mirrors",
    )


def handler_for(settings, *, pull_override=None, comparison_override=None, token_override=None):
    import jwt
    from cryptography.hazmat.primitives import serialization

    public = serialization.load_pem_private_key(
        settings.private_key_file.read_bytes(), password=None
    ).public_key()

    def handler(request):
        assert request.url.host == "api.github.com"
        assert request.url.scheme == "https"
        if request.url.path == "/app/installations/456/access_tokens":
            claims = jwt.decode(
                request.headers["authorization"].split(" ")[1], public, algorithms=["RS256"]
            )
            assert claims["iss"] == "123"
            assert claims["exp"] - claims["iat"] <= 600
            assert json.loads(request.content) == {
                "repositories": ["project"],
                "permissions": {"contents": "read", "pull_requests": "read"},
            }
            payload = {
                "token": TOKEN,
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                "permissions": {"contents": "read", "pull_requests": "read", "metadata": "read"},
            }
            payload.update(token_override or {})
            return httpx.Response(201, json=payload)
        assert request.headers["authorization"] == "Bearer " + TOKEN
        if request.url.path == "/repos/Example/project/pulls/7":
            payload = {
                "number": 7,
                "base": {
                    "sha": BASE,
                    "repo": {
                        "full_name": "example/PROJECT",
                        "clone_url": "https://attacker.invalid/not-used",
                    },
                },
                "head": {
                    "sha": HEAD,
                    "repo": {"full_name": "ForkOwner/project", "clone_url": "ext::not-used"},
                },
            }
            payload.update(pull_override or {})
            return httpx.Response(200, json=payload)
        assert request.url.path == f"/repos/Example/project/compare/{BASE}...{HEAD}"
        assert request.url.params["per_page"] == "1"
        payload = {"base_commit": {"sha": BASE}, "merge_base_commit": {"sha": MERGE}}
        payload.update(comparison_override or {})
        return httpx.Response(200, json=payload)

    return handler


async def test_app_jwt_exchange_and_immutable_pr_comparison(app_settings):
    client = GitHubAppClient(app_settings, transport=httpx.MockTransport(handler_for(app_settings)))
    metadata = await client.get_pull_request("EXAMPLE/PROJECT", 7, expected_head_sha=HEAD)
    assert metadata.repository == "Example/project"
    assert metadata.base_sha == BASE
    assert metadata.head_sha == HEAD
    assert metadata.effective_base_sha == MERGE
    assert TOKEN not in repr(metadata)


def test_fetch_uses_fixed_host_private_askpass_pinned_refs_and_no_checkout(app_settings):
    commands = []
    auth_paths = []

    def runner(command, *, cwd, env, timeout, max_output_bytes, max_disk_bytes):
        commands.append(command)
        assert cwd.is_relative_to(app_settings.mirror_root)
        assert env["HENKA_GITHUB_TOKEN"] == TOKEN
        assert "AWS_SECRET_ACCESS_KEY" not in env
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_ALLOW_PROTOCOL"] == "https"
        assert env["GIT_CONFIG_GLOBAL"] == os.devnull
        assert 0 < timeout <= app_settings.timeout_seconds
        assert max_output_bytes == 1_000_000
        assert max_disk_bytes == app_settings.max_disk_bytes
        askpass = Path(env["GIT_ASKPASS"])
        auth_paths.append(askpass)
        assert askpass.stat().st_mode & 0o777 == 0o700
        assert TOKEN not in askpass.read_text()
        assert TOKEN not in json.dumps(command)
        if "rev-parse" in command:
            ref = command[-1]
            return (
                (MERGE if "effective-base" in ref else HEAD if "head" in ref else BASE) + "\n"
            ).encode()
        return b""

    client = GitHubAppClient(app_settings, git_runner=runner)
    result = client._fetch(PullRequestMetadata("Example/project", 7, BASE, HEAD, MERGE, TOKEN))
    assert result.effective_base_sha == MERGE
    assert result.mirror_path.is_dir()
    assert all(not path.exists() for path in auth_paths)
    fetch = next(command for command in commands if "fetch" in command)
    assert "https://github.com/Example/project.git" in fetch
    assert "--depth=1" in fetch
    assert f"{HEAD}:refs/henka/head" in fetch
    assert f"{MERGE}:refs/henka/effective-base" in fetch
    assert not any("checkout" in command or "submodule" in command for command in commands)


async def test_unregistered_repository_cannot_trigger_http(app_settings):
    calls = []
    client = GitHubAppClient(
        app_settings, transport=httpx.MockTransport(lambda request: calls.append(request))
    )
    with pytest.raises(GitHubAppError, match="not deployment-authorized"):
        await client.get_pull_request("attacker/project", 7)
    assert not calls


@pytest.mark.parametrize(
    "name",
    [
        "../project",
        "Example/..",
        "https://github.com/Example/project",
        "Example/project.git?token=secret",
    ],
)
async def test_invalid_repository_shapes_rejected(app_settings, name):
    with pytest.raises(GitHubAppError, match="identity"):
        await GitHubAppClient(app_settings).get_pull_request(name, 7)


async def test_stale_head_rejected_before_fetch(app_settings):
    client = GitHubAppClient(app_settings, transport=httpx.MockTransport(handler_for(app_settings)))
    with pytest.raises(GitHubAppError, match="head changed"):
        await client.get_pull_request("Example/project", 7, expected_head_sha="d" * 40)


async def test_response_repository_substitution_rejected(app_settings):
    handler = handler_for(
        app_settings,
        pull_override={"base": {"sha": BASE, "repo": {"full_name": "attacker/project"}}},
    )
    with pytest.raises(GitHubAppError, match="invalid repository"):
        await GitHubAppClient(
            app_settings, transport=httpx.MockTransport(handler)
        ).get_pull_request("Example/project", 7)


async def test_comparison_identity_substitution_rejected(app_settings):
    handler = handler_for(app_settings, comparison_override={"base_commit": {"sha": "d" * 40}})
    with pytest.raises(GitHubAppError, match="comparison response"):
        await GitHubAppClient(
            app_settings, transport=httpx.MockTransport(handler)
        ).get_pull_request("Example/project", 7)


async def test_installation_token_write_permissions_rejected(app_settings):
    handler = handler_for(app_settings, token_override={"permissions": {"contents": "write"}})
    with pytest.raises(GitHubAppError, match="not read-only"):
        await GitHubAppClient(
            app_settings, transport=httpx.MockTransport(handler)
        ).get_pull_request("Example/project", 7)


async def test_http_errors_do_not_echo_tokens_or_remote_content(app_settings):
    client = GitHubAppClient(
        app_settings, transport=httpx.MockTransport(lambda r: httpx.Response(500, text=TOKEN))
    )
    with pytest.raises(GitHubAppError) as error:
        await client.get_pull_request("Example/project", 7)
    assert TOKEN not in str(error.value)
    assert "HTTP 500" in str(error.value)


async def test_redirects_not_followed(app_settings):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://attacker.invalid"})

    with pytest.raises(GitHubAppError, match="HTTP 302"):
        await GitHubAppClient(
            app_settings, transport=httpx.MockTransport(handler)
        ).get_pull_request("Example/project", 7)
    assert calls == ["api.github.com"]


def test_failed_fetch_is_sanitized_and_own_mirror_cleaned(app_settings):
    def runner(*args, **kwargs):
        raise RuntimeError("remote echoed " + TOKEN)

    with pytest.raises(GitHubAppError) as error:
        GitHubAppClient(app_settings, git_runner=runner)._fetch(
            PullRequestMetadata("Example/project", 7, BASE, HEAD, MERGE, TOKEN)
        )
    assert TOKEN not in str(error.value)
    assert not list(app_settings.mirror_root.iterdir())


def test_git_runner_real_bare_init_has_no_hooks(app_settings):
    import shutil

    root = app_settings.mirror_root
    root.mkdir()
    result = run_git(
        [shutil.which("git") or "git", "init", "--bare", "--template=", str(root)],
        cwd=root,
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        },
        timeout=5,
        max_output_bytes=100_000,
        max_disk_bytes=1_000_000,
    )
    assert b"Initialized empty Git repository" in result
    assert not (root / "hooks").exists()


def test_git_runner_kills_on_output_limit(tmp_path):
    import sys

    with pytest.raises(GitHubAppError, match="output budget"):
        run_git(
            [sys.executable, "-c", "print('x' * 10000)"],
            cwd=tmp_path,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            timeout=5,
            max_output_bytes=100,
            max_disk_bytes=1_000_000,
        )


def test_configuration_allowlist_filtering(app_settings, monkeypatch):
    monkeypatch.setenv("HENKA_GITHUB_APP_ID", "123")
    monkeypatch.setenv("HENKA_GITHUB_APP_PRIVATE_KEY_FILE", str(app_settings.private_key_file))
    monkeypatch.setenv("HENKA_GITHUB_INSTALLATIONS", '{"Example/project":456,"Other/project":789}')
    monkeypatch.setenv("HENKA_GITHUB_MIRROR_ROOT", str(app_settings.mirror_root))
    configured = GitHubAppSettings.from_env(["example/PROJECT"])
    assert configured.installations == {"Example/project": 456}


def test_invalid_private_key_error_is_safe(app_settings):
    app_settings.private_key_file.write_text("not a key " + TOKEN)
    with pytest.raises(GitHubAppError) as error:
        GitHubAppClient(app_settings)._jwt()
    assert TOKEN not in str(error.value)


async def test_expired_installation_token_is_rejected(app_settings):
    handler = handler_for(app_settings, token_override={"expires_at": "2020-01-01T00:00:00Z"})
    with pytest.raises(GitHubAppError, match="token response is invalid"):
        await GitHubAppClient(
            app_settings, transport=httpx.MockTransport(handler)
        ).get_pull_request("Example/project", 7)


def test_mismatched_fetched_identity_is_rejected_and_cleaned(app_settings):
    def runner(command, **kwargs):
        return ("d" * 40 + "\n").encode() if "rev-parse" in command else b""

    with pytest.raises(GitHubAppError, match="immutable identity"):
        GitHubAppClient(app_settings, git_runner=runner)._fetch(
            PullRequestMetadata("Example/project", 7, BASE, HEAD, MERGE, TOKEN)
        )
    assert not list(app_settings.mirror_root.iterdir())


async def test_full_ingestion_keeps_api_merge_base_and_fixed_fetch_host(app_settings):
    def runner(command, **kwargs):
        if "rev-parse" in command:
            value = (
                MERGE
                if "effective-base" in command[-1]
                else HEAD
                if "head" in command[-1]
                else BASE
            )
            return (value + "\n").encode()
        return b""

    client = GitHubAppClient(
        app_settings, transport=httpx.MockTransport(handler_for(app_settings)), git_runner=runner
    )
    snapshot = await client.ingest_pull_request("Example/project", 7, expected_head_sha=HEAD)
    assert snapshot.base_sha == BASE
    assert snapshot.effective_base_sha == MERGE
    assert snapshot.head_sha == HEAD
    assert snapshot.comparison == "github-merge-base"
    assert snapshot.mirror_path.is_relative_to(app_settings.mirror_root)


def test_discard_snapshot_is_scoped_and_rejects_symlinks(app_settings, tmp_path):
    import hashlib

    app_settings.mirror_root.mkdir()
    digest = hashlib.sha256(b"example/project").hexdigest()[:12]
    mirror = app_settings.mirror_root / f"pr-{digest}-7-fixture"
    mirror.mkdir()
    snapshot = PullRequestSnapshot("Example/project", 7, BASE, HEAD, MERGE, mirror)
    discard_snapshot(snapshot, app_settings)
    assert not mirror.exists()
    external = tmp_path / "external"
    external.mkdir()
    for invalid in (external, app_settings.mirror_root):
        with pytest.raises(GitHubAppError, match="outside"):
            discard_snapshot(
                PullRequestSnapshot("Example/project", 7, BASE, HEAD, MERGE, invalid), app_settings
            )
    mirror.symlink_to(external, target_is_directory=True)
    with pytest.raises(GitHubAppError, match="symlink"):
        discard_snapshot(snapshot, app_settings)
    assert external.exists()


def test_fetch_cancellation_cleans_partial_mirror(app_settings):
    calls = 0

    def runner(command, **kwargs):
        nonlocal calls
        calls += 1
        return b""

    with pytest.raises(GitHubAppError, match="cancelled"):
        GitHubAppClient(app_settings, git_runner=runner)._fetch(
            PullRequestMetadata("Example/project", 7, BASE, HEAD, MERGE, TOKEN),
            cancelled=lambda: calls >= 1,
        )
    assert calls == 1
    assert not list(app_settings.mirror_root.iterdir())


async def test_cancelled_ingestion_waits_for_ownership_and_removes_mirror(app_settings):
    import asyncio
    import threading

    started = threading.Event()
    release = threading.Event()

    def runner(command, **kwargs):
        started.set()
        assert release.wait(3)
        return b""

    client = GitHubAppClient(
        app_settings, transport=httpx.MockTransport(handler_for(app_settings)), git_runner=runner
    )
    task = asyncio.create_task(client.ingest_pull_request("Example/project", 7))
    for _ in range(200):
        if started.is_set():
            break
        await asyncio.sleep(0.005)
    assert started.is_set()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not list(app_settings.mirror_root.iterdir())
