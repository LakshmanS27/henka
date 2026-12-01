import subprocess

from henka_backend.application.repositories import git


def test_git_trust_exception_is_scoped_and_transports_are_disabled(tmp_path, monkeypatch):
    captured = {}

    def run(command, **kwargs):
        captured["command"], captured["environment"] = command, kwargs["env"]
        return subprocess.CompletedProcess(command, 0, ".git\n", "")

    monkeypatch.setattr(subprocess, "run", run)
    assert git(tmp_path, "rev-parse", "--git-dir") == ".git"
    assert f"safe.directory={tmp_path}" in captured["command"]
    assert "safe.directory=*" not in captured["command"]
    assert captured["environment"]["GIT_ALLOW_PROTOCOL"] == ""
    assert captured["environment"]["GIT_CONFIG_GLOBAL"].endswith("null")
