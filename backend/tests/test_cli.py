import hashlib
import json
import subprocess

from henka_backend.cli.main import app
from typer.testing import CliRunner


def test_deterministic_cli_writes_grounded_bundle_without_server_or_models(
    git_repo, tmp_path, monkeypatch
):
    for variable in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "HENKA_AI_PROFILES",
        "HENKA_AI_PROFILES_FILE",
    ):
        monkeypatch.delenv(variable, raising=False)
    output = tmp_path / "report"
    before = subprocess.check_output(["git", "-C", str(git_repo), "status", "--porcelain"])
    result = CliRunner().invoke(
        app,
        [
            "analyze",
            "--repo",
            str(git_repo),
            "--base",
            "main",
            "--target",
            "change",
            "--output",
            str(output),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["mode"] == "deterministic"
    assert report["changed_symbols"]
    assert report["impact_paths"]
    assert report["evidence"]
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["target_sha"] == report["target_sha"]
    for name, record in manifest["files"].items():
        assert hashlib.sha256((output / name).read_bytes()).hexdigest() == record["sha256"]
    assert before == subprocess.check_output(["git", "-C", str(git_repo), "status", "--porcelain"])
