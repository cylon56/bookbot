"""Helpers for the tests of a book repo. Import them from your own tests.

  from bookbot.testing import copy_repo, no_gpg_env

  def test_x(tmp_path, monkeypatch):
      repo = copy_repo(FIXTURE, tmp_path / "repo")
      for key, value in no_gpg_env().items():
          monkeypatch.setenv(key, value)
"""

import shutil
from pathlib import Path


def copy_repo(src: Path | str, dst: Path | str) -> Path:
    """Copy a fixture repo to dst (a temporary folder) and return dst. Caches and the .git folder stay out."""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", ".git", ".pytest_cache"))
    return Path(dst)


def no_gpg_env() -> dict[str, str]:
    """The environment variables that turn off the signing of git commits and tags in a test."""
    return {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "commit.gpgsign",
        "GIT_CONFIG_VALUE_0": "false",
        "GIT_CONFIG_KEY_1": "tag.gpgsign",
        "GIT_CONFIG_VALUE_1": "false",
    }
