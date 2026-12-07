"""The example plugin of examples/bookbot-hello (docs/plugins.md walks through it) loads through its real entry point
and works on each surface. Its own tests run too, so the example in the docs cannot rot."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from bookbot import ops
from bookbot.testing import OpHarness, install_source, make_repo

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "bookbot-hello"


@pytest.fixture
def site(tmp_path, monkeypatch):
    folder = install_source(tmp_path / "site", EXAMPLE)
    monkeypatch.syspath_prepend(str(folder))
    return folder


def test_the_example_loads_and_the_doctor_runs_its_check(tmp_path, site):
    repo = make_repo(tmp_path / "repo", plugins={"hello": {"surfaces": ["cli", "api", "ui"],
                                                           "config": {"greeting": "Hi"}}})
    h = OpHarness(repo)
    state = h.states["hello"]
    assert (state.status, state.dist, state.version) == ("ok", "bookbot-hello", "0.1.0"), state.errors
    assert state.ops == ["hello.greet", "hello.note"] and state.capabilities["writes"] is True
    assert h.call("hello.greet", surface="ui")["text"] == "Hi, 1 book(s)"
    doctor = ops.run("plugins.doctor", {"root": str(repo)})
    assert doctor["ok"] and any(p["plugin"] == "hello" and "notes_file" in p["text"] for p in doctor["problems"])


@pytest.mark.subprocess
def test_the_example_on_the_command_line_and_its_own_tests(tmp_path, site):
    repo = make_repo(tmp_path / "repo", plugins={"hello": {}})
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(site), os.environ.get("PYTHONPATH", "")])}
    done = subprocess.run([sys.executable, "-m", "bookbot", "hello.note", "--text", "first", "--no-dry-run"],
                          cwd=repo, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout)["lines"] == 1 and (repo / "notes" / "hello.txt").read_text() == "first\n"
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=EXAMPLE,
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stdout[-3000:]
