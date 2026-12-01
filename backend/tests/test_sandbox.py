from __future__ import annotations

import json
import subprocess

import pytest
from henka_backend.application.sandbox import run_targeted_tests

IMAGE = "sha256:" + "a" * 64


def test_sandbox_rejects_unpinned_images_and_escaping_selectors(git_repo):
    with pytest.raises(ValueError, match="pinned"):
        run_targeted_tests(git_repo, "change", image="python:latest", selectors=["tests"])
    with pytest.raises(ValueError, match="inside"):
        run_targeted_tests(git_repo, "change", image=IMAGE, selectors=["../../etc"])
    with pytest.raises(ValueError, match="relative"):
        run_targeted_tests(git_repo, "change", image=IMAGE, selectors=["--override-ini"])


def test_sandbox_has_no_network_secrets_or_writable_source_and_cleans_up(git_repo, monkeypatch):
    calls = []
    container_id = "b" * 64

    def docker(*args, timeout=15):
        calls.append(args)
        if args[0] == "create":
            return subprocess.CompletedProcess(args, 0, container_id + "\n", "")
        if args[0] == "inspect":
            return subprocess.CompletedProcess(
                args, 0, json.dumps({"Running": False, "ExitCode": 0}), ""
            )
        if args[0] == "logs":
            return subprocess.CompletedProcess(
                args,
                0,
                '__HENKA_EXECUTION__{"collected":1,"executed":0,"call_failures":0,"setup_failures":0}\n',
                "",
            )
        return subprocess.CompletedProcess(args, 0, "test passed\n", "")

    monkeypatch.setenv("OPENAI_API_KEY", "never-copy-to-container")
    monkeypatch.setattr("henka_backend.application.sandbox.docker_command", docker)
    result = run_targeted_tests(
        git_repo, "change", image=IMAGE, selectors=["test_pricing.py"], collect_only=True
    )
    assert result.status == "collection_completed"
    create = calls[0]
    assert "--network=none" in create
    assert "--read-only" in create
    assert "--cap-drop=ALL" in create
    assert "--user=65534:65534" in create
    assert any("target=/workspace,readonly" in arg for arg in create)
    assert "--collect-only" in create
    assert "addopts=" in create
    assert "PYTEST_ADDOPTS=" in create
    assert "compress=false" in create
    assert result.tests_collected == 1
    assert result.tests_executed == 0
    assert not any(
        "OPENAI" in arg or "never-copy" in arg or "docker.sock" in arg
        for call in calls
        for arg in call
    )
    assert calls[-1] == ("rm", "--force", container_id)


def test_sandbox_cancellation_kills_then_removes_container(git_repo, monkeypatch):
    calls = []
    container_id = "c" * 64

    def docker(*args, timeout=15):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, container_id if args[0] == "create" else "", "")

    monkeypatch.setattr("henka_backend.application.sandbox.docker_command", docker)
    result = run_targeted_tests(
        git_repo, "change", image=IMAGE, selectors=["tests"], cancelled=lambda: True
    )
    assert result.status == "cancelled"
    assert ("kill", container_id) in calls
    assert calls[-1] == ("rm", "--force", container_id)


@pytest.mark.parametrize("exit_code", [2, 3, 4, 5, 70, 137])
def test_collection_runner_or_resource_failure_is_not_a_test_regression(
    git_repo, monkeypatch, exit_code
):
    container_id = "d" * 64

    def docker(*args, timeout=15):
        if args[0] == "create":
            return subprocess.CompletedProcess(args, 0, container_id, "")
        if args[0] == "inspect":
            return subprocess.CompletedProcess(
                args, 0, json.dumps({"Running": False, "ExitCode": exit_code}), ""
            )
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("henka_backend.application.sandbox.docker_command", docker)
    result = run_targeted_tests(git_repo, "change", image=IMAGE, selectors=["tests"])
    assert result.status == "setup_failed"
    assert result.exit_code == exit_code
    assert "-I" in result.command
    assert "import pytest" in result.command[result.command.index("-c") + 1]


def test_create_timeout_cleans_up_by_known_container_name(git_repo, monkeypatch):
    calls = []

    def docker(*args, timeout=15):
        calls.append(args)
        if args[0] == "create":
            raise subprocess.TimeoutExpired("docker create", timeout)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("henka_backend.application.sandbox.docker_command", docker)
    result = run_targeted_tests(git_repo, "change", image=IMAGE, selectors=["tests"])
    assert result.status == "setup_failed"
    assert calls[-1] == ("rm", "--force", f"henka-{result.id}")
