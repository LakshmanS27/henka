"""Thirty controlled changes grouped by mutation family to avoid split leakage."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Scenario:
    id: str
    family: str
    split: str
    base_files: dict[str, str]
    target_files: dict[str, str]
    expected_consumers: list[str]
    expected_tests: list[str] = field(default_factory=list)
    expected_categories: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    renamed_files: dict[str, str] = field(default_factory=dict)
    benign: bool = False
    unresolved_expected: bool = False
    supported: bool = True


def scenarios() -> list[Scenario]:
    cases: list[Scenario] = []
    splits = {
        "signature": "development",
        "returns": "development",
        "alias": "development",
        "relative": "development",
        "cycle": "development",
        "benign_comments": "development",
        "deletion": "validation",
        "dynamic": "validation",
        "rename": "holdout",
        "benign_docs": "holdout",
    }
    for variant in range(3):
        value = variant + 1
        function = f"calculate_{variant}"
        caller = f"consume_{variant}"
        test = f"test_consume_{variant}"
        common = {
            "lib.py": f"def {function}(value):\n    return value + {value}\n",
            "app.py": f"from lib import {function}\ndef {caller}(value):\n    return {function}(value)\n",
            "tests/test_app.py": f"from app import {caller}\ndef {test}():\n    assert {caller}(1) == {value + 1}\n",
        }
        consumers = [f"app.py:{caller}", f"tests/test_app.py:{test}"]
        test_ids = [f"tests/test_app.py:{test}"]
        for family in splits:
            base = dict(common)
            target: dict[str, str] = {}
            expected = list(consumers)
            expected_tests = list(test_ids)
            categories: list[str] = []
            rename: dict[str, str] = {}
            benign = unresolved = False
            if family == "signature":
                target["lib.py"] = (
                    f"def {function}(value, required):\n    return value + required + {value}\n"
                )
                categories = ["signature-contract"]
            elif family == "returns":
                target["lib.py"] = (
                    f"def {function}(value):\n    if value > {value}:\n        return {{'amount': value}}\n    return None\n"
                )
                categories = ["return-contract"]
            elif family == "deletion":
                target["lib.py"] = "# public function was removed\n"
                categories = ["removed-contract"]
            elif family == "alias":
                base["app.py"] = (
                    f"import lib as pricing\nfrom lib import {function} as calculate\ndef {caller}(value):\n    return pricing.{function}(value) + calculate(value)\n"
                )
                target["lib.py"] = f"def {function}(value):\n    return value * {value + 2}\n"
                categories = ["return-contract"]
            elif family == "relative":
                base = {
                    "src/pkg/__init__.py": "",
                    "src/pkg/lib.py": common["lib.py"],
                    "src/pkg/app.py": f"from .lib import {function}\ndef {caller}(value):\n    return {function}(value)\n",
                    "tests/test_app.py": f"from pkg.app import {caller}\ndef {test}():\n    assert {caller}(1) == {value + 1}\n",
                }
                target["src/pkg/lib.py"] = (
                    f"def {function}(value):\n    return value * {value + 2}\n"
                )
                expected = [f"src/pkg/app.py:{caller}", f"tests/test_app.py:{test}"]
                categories = ["return-contract"]
            elif family == "cycle":
                base = {
                    "cycle.py": f"def {function}(value):\n    return helper(value)\ndef helper(value):\n    return {function}(value)\ndef {caller}(value):\n    return {function}(value)\n",
                }
                target["cycle.py"] = base["cycle.py"].replace(
                    "return helper(value)", f"return helper(value) + {value}"
                )
                expected = ["cycle.py:helper", f"cycle.py:{caller}"]
                expected_tests = []
                categories = ["return-contract"]
            elif family == "dynamic":
                base["app.py"] = (
                    f"import lib\ndef {caller}(value, name):\n    return getattr(lib, name)(value)\n"
                )
                base.pop("tests/test_app.py")
                target["lib.py"] = f"def {function}(value):\n    return value * {value + 2}\n"
                expected = []
                expected_tests = []
                unresolved = True
            elif family == "rename":
                rename = {"lib.py": "pricing.py"}
                # Consumer migration intentionally absent. Base paths must remain
                # available even when the target import no longer resolves.
                categories = ["behavioral-impact"]
            elif family == "benign_comments":
                target["lib.py"] = f"# Explain calculation variant {variant}\n" + common["lib.py"]
                expected, expected_tests, benign = [], [], True
            elif family == "benign_docs":
                base["README.md"] = f"Example {variant}\n"
                target["README.md"] = f"Expanded usage notes for example {variant}\n"
                expected, expected_tests, benign = [], [], True
            cases.append(
                Scenario(
                    id=f"{family}-{variant + 1:02}",
                    family=family,
                    split=splits[family],
                    base_files=base,
                    target_files=target,
                    expected_consumers=expected,
                    expected_tests=expected_tests,
                    expected_categories=categories,
                    renamed_files=rename,
                    benign=benign,
                    unresolved_expected=unresolved,
                )
            )
    return sorted(cases, key=lambda item: item.id)


def build_scenario(case: Scenario, directory: Path) -> tuple[Path, str, str]:
    repo = directory / case.id
    repo.mkdir(parents=True, exist_ok=False)
    environment = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+00:00",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+00:00",
    }

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def write(files: dict[str, str]) -> None:
        for name, source in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source)

    git("init", "--initial-branch=main")
    git("config", "user.name", "HENKA Benchmark")
    git("config", "user.email", "benchmark@example.invalid")
    write(case.base_files)
    git("add", "--all")
    git("commit", "-m", "base")
    base_sha = git("rev-parse", "HEAD")
    for source, target in case.renamed_files.items():
        (repo / target).parent.mkdir(parents=True, exist_ok=True)
        (repo / source).rename(repo / target)
    for name in case.deleted_files:
        (repo / name).unlink()
    write(case.target_files)
    git("add", "--all")
    git("commit", "--allow-empty", "-m", "target")
    return repo, base_sha, git("rev-parse", "HEAD")


def write_ground_truth(path: Path) -> None:
    # These annotations never enter a generated fixture's tracked source tree.
    path.write_text(json.dumps([asdict(case) for case in scenarios()], indent=2) + "\n")
