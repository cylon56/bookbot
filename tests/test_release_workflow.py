"""The release workflow (.github/workflows/release.yml): the build job runs no test and installs only the hashed
build backend; the tests run with uv.lock; each action is pinned by its commit SHA."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RELEASE = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())


def runs(job: str) -> str:
    return "\n".join(step.get("run", "") for step in RELEASE["jobs"][job]["steps"])


def test_the_build_job_runs_no_test_and_pins_the_build_backend():
    build = RELEASE["jobs"]["build"]
    assert build["needs"] == "test"
    text = runs("build")
    for word in ("pytest", "npx", "uv sync", "uv run"):
        assert word not in text, word
    assert "--build-constraints scripts/build-constraints.txt --require-hashes" in text
    assert "SOURCE_DATE_EPOCH" in text
    constraints = (ROOT / "scripts/build-constraints.txt").read_text()
    assert re.search(r"^hatchling==\S+ \\$", constraints, re.M) and "--hash=sha256:" in constraints


def test_the_tests_run_with_the_lock_and_no_node():
    test = RELEASE["jobs"]["test"]
    assert test["env"]["BOOKBOT_NO_NODE"] == "1"
    assert "uv sync --locked" in runs("test") and "uv run --locked pytest" in runs("test")
    assert (ROOT / "uv.lock").is_file() and "uv.lock" not in (ROOT / ".gitignore").read_text().split()


def test_least_privilege_and_sha_pins():
    assert RELEASE["permissions"] == {}
    for name, job in RELEASE["jobs"].items():
        assert "id-token" not in job.get("permissions", {}) or name == "publish"
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_the_lock_matches_pyproject():
    done = subprocess.run(["uv", "lock", "--check", "--offline"], cwd=ROOT, capture_output=True, text=True,
                          check=False, timeout=120)
    assert done.returncode == 0, done.stderr


def test_the_wheel_is_smoke_tested_on_three_systems_before_anything_is_published():
    smoke = RELEASE["jobs"]["smoke"]
    assert smoke["needs"] == "build" and smoke["permissions"] == {"contents": "read"}
    assert smoke["strategy"]["matrix"]["os"] == ["ubuntu-latest", "macos-latest", "windows-latest"]
    text = runs("smoke")
    assert "uv tool install --python 3.13" in text and ".whl" in text
    assert "bookbot init" in text and "--demo" in text and "bookbot check.all" in text
    for word in ("pytest", "uv sync", "npx"):
        assert word not in text, word
    assert "smoke" in RELEASE["jobs"]["publish"]["needs"]
    release = RELEASE["jobs"]["github-release"]
    assert "smoke" in release["needs"] and "needs.smoke.result == 'success'" in release["if"]
