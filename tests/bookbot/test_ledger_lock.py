"""Tests for the ledger lock (bookbot/write/lock.py) and its use in the MCP guard."""

import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import bookbot
from bookbot.write.lock import HELD_ENV, LedgerBusy, ledger_lock

SRC = str(Path(bookbot.__file__).resolve().parents[1])  # The folder that holds the bookbot package.


def hold(root: Path, seconds: float, purpose: str = "test holder") -> tuple[subprocess.Popen, int]:
    """A second process that holds the lock for a time. Returns (process, real holder pid) once it has the lock."""
    code = textwrap.dedent(f"""
        import os, sys, time
        sys.path.insert(0, {SRC!r})
        from bookbot.write.lock import ledger_lock
        with ledger_lock({str(root)!r}, purpose={purpose!r}):
            print(f"held {{os.getpid()}}", flush=True)
            time.sleep({seconds})
    """)
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace")
    line = p.stdout.readline().strip()
    assert line.startswith("held "), line
    return p, int(line.split()[1])


def test_other_process_gets_busy_with_the_holder_named(tmp_path):
    p, holder_pid = hold(tmp_path, 5, "nightly import")
    try:
        with pytest.raises(LedgerBusy) as exc, ledger_lock(tmp_path):
            pass
        assert f"pid {holder_pid}" in str(exc.value)
        assert "nightly import" in str(exc.value)
    finally:
        p.kill()
        p.wait()


def test_wait_succeeds_after_release(tmp_path):
    p, _ = hold(tmp_path, 1)
    try:
        t0 = time.monotonic()
        with ledger_lock(tmp_path, wait=10):
            assert time.monotonic() - t0 >= 0.5
    finally:
        p.wait()


def test_wait_times_out(tmp_path):
    p, _ = hold(tmp_path, 5)
    try:
        t0 = time.monotonic()
        with pytest.raises(LedgerBusy), ledger_lock(tmp_path, wait=0.3):
            pass
        assert time.monotonic() - t0 >= 0.3
    finally:
        p.kill()
        p.wait()


def test_lock_is_free_after_exit(tmp_path):
    with ledger_lock(tmp_path):
        pass
    with ledger_lock(tmp_path):
        pass


def test_reentrant_in_one_process(tmp_path):
    with ledger_lock(tmp_path), ledger_lock(tmp_path), ledger_lock(tmp_path, wait=0):
        pass
    # Still held after an inner block ends.
    p_busy = None
    with ledger_lock(tmp_path):
        with ledger_lock(tmp_path):
            pass
        p_busy = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {SRC!r})
            from bookbot.write.lock import ledger_lock, LedgerBusy
            try:
                with ledger_lock({str(tmp_path)!r}):
                    pass
            except LedgerBusy:
                sys.exit(7)
        """)], check=False).returncode
    assert p_busy == 7


def test_env_inheritance_skips_the_lock(tmp_path, monkeypatch):
    p, _ = hold(tmp_path, 5)
    try:
        monkeypatch.setenv(HELD_ENV, "1")
        with ledger_lock(tmp_path):  # The parent holds it for us.
            pass
    finally:
        p.kill()
        p.wait()
