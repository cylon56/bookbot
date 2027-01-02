"""Tests for single-writer lease and signed bundle replication (file:// and mocked S3)."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

from bookbot import config
from bookbot.storage import (
    BundleCheckError,
    BundleError,
    BundleSignatureError,
    FileObjectStore,
    LeaseHeldError,
    LeaseTamperedError,
    S3ObjectStore,
    StorageError,
    fetch_bundle,
    lease_release,
    lease_status,
    lease_take,
    publish_bundle,
    strip_document_directives,
)
from bookbot.storage.bundle import main as bundle_cli
from bookbot.storage.lease import main as lease_cli


class _FakeS3Error(Exception):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class _FakeS3Client:
    def __init__(self):
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}

    def get_object(self, Bucket: str, Key: str):
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise _FakeS3Error("NoSuchKey", 404)
        body, etag = item
        return {"Body": io.BytesIO(body), "ETag": f'"{etag}"'}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **kwargs):
        cur = self.objects.get((Bucket, Key))
        if kwargs.get("IfNoneMatch") == "*" and cur is not None:
            raise _FakeS3Error("PreconditionFailed", 412)
        if "IfMatch" in kwargs:
            if cur is None or cur[1] != kwargs["IfMatch"]:
                raise _FakeS3Error("PreconditionFailed", 412)
        etag = hashlib.md5(Body).hexdigest()
        self.objects[(Bucket, Key)] = (Body, etag)
        return {"ETag": f'"{etag}"'}

    def delete_object(self, Bucket: str, Key: str):
        self.objects.pop((Bucket, Key), None)


def _make_bundle_repo(root: Path, *, bad_beancount: bool = False) -> Path:
    acme = root / "books" / "acme"
    acme.mkdir(parents=True, exist_ok=True)
    extra = "\n2026-01-01 balance Assets:Checking 999.00 USD\n" if bad_beancount else ""
    (acme / "main.beancount").write_text(
        'option "title" "Acme"\n'
        'option "operating_currency" "USD"\n'
        'option "documents" "docs"\n'
        '2026-01-01 open Assets:Checking USD\n'
        '2026-01-01 open Expenses:Supplies USD\n'
        '2026-01-05 document Assets:Checking "docs/statement.pdf"\n'
        '  source: "upload"\n'
        '2026-01-10 * "Vendor" "Paper"\n'
        '  Assets:Checking -20.00 USD\n'
        '  Expenses:Supplies 20.00 USD\n'
        f'{extra}',
        encoding="utf-8",
    )
    (acme / "dashboards.tsx").write_text("export const dashboards = [];\n", encoding="utf-8")
    (root / "books.yaml").write_text(
        "books:\n"
        "  acme:\n"
        "    main: books/acme/main.beancount\n"
        "    ledger_dir: books/acme\n",
        encoding="utf-8",
    )
    config._load.cache_clear()
    return root


def test_lease_lifecycle_expiry_tamper_and_s3_cas(tmp_path):
    key = b"lease-signing-secret-key"
    t0 = dt.datetime(2026, 6, 1, 12, 0, 0, tzinfo=dt.UTC)

    for store in (FileObjectStore(tmp_path / "fstore"), S3ObjectStore("acme-bucket", "prod", client=_FakeS3Client())):
        assert lease_status(store, key, now=t0)["active"] is False

        st1 = lease_take(store, key, "worker-1", ttl_seconds=60, now=t0)
        assert st1["active"] is True and st1["holder"] == "worker-1" and st1["generation"] == 1

        # Second holder blocked while active.
        with pytest.raises(LeaseHeldError):
            lease_take(store, key, "worker-2", ttl_seconds=60, now=t0 + dt.timedelta(seconds=30))
        with pytest.raises(LeaseHeldError):
            lease_release(store, key, "worker-2", now=t0 + dt.timedelta(seconds=30))

        # After expiry, worker-2 can take over with incremented generation.
        st2 = lease_take(store, key, "worker-2", ttl_seconds=60, now=t0 + dt.timedelta(seconds=61))
        assert st2["active"] is True and st2["holder"] == "worker-2" and st2["generation"] == 2

        # Force takeover by worker-3.
        st3 = lease_take(store, key, "worker-3", ttl_seconds=60, force=True, now=t0 + dt.timedelta(seconds=70))
        assert st3["generation"] == 3 and st3["holder"] == "worker-3"

        rel = lease_release(store, key, "worker-3", now=t0 + dt.timedelta(seconds=80))
        assert rel["active"] is False and rel["released"] is True and rel["generation"] == 3

        # Tampered HMAC fails closed.
        raw = json.loads(store.get("lease.json").decode("utf-8"))
        raw["payload"]["holder"] = "attacker"
        store.put("lease.json", json.dumps(raw).encode("utf-8"))
        with pytest.raises(LeaseTamperedError):
            lease_status(store, key, now=t0 + dt.timedelta(seconds=80))


def test_s3_store_lazy_imports_boto3(monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(StorageError, match="boto3 is required"):
        S3ObjectStore("acme-bucket")


def test_lease_cli_json(tmp_path, monkeypatch, capsys):
    store_uri = f"file://{(tmp_path / 'store').as_posix()}"
    monkeypatch.setenv("BOOKBOT_LEASE_KEY", "cli-secret")
    assert lease_cli(["take", "--store", store_uri, "--holder", "node-a"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["holder"] == "node-a" and out["generation"] == 1
    assert lease_cli(["status", "--store", store_uri]) == 0
    assert json.loads(capsys.readouterr().out)["active"] is True
    assert lease_cli(["release", "--store", store_uri, "--holder", "node-a"]) == 0
    assert json.loads(capsys.readouterr().out)["released"] is True


def test_strip_document_directives():
    src = (
        'option "documents" "docs"\n'
        '2026-01-01 open Assets:Checking USD\n'
        '2026-01-05 document Assets:Checking "docs/a.pdf"\n'
        '  note: "receipt"\n'
        '2026-01-10 * "Store" "Item"\n'
        '  Assets:Checking -5.00 USD\n'
    )
    out = strip_document_directives(src)
    assert 'option "documents"' not in out
    assert "document Assets:Checking" not in out
    assert 'note: "receipt"' not in out
    assert '2026-01-10 * "Store" "Item"' in out


def test_bundle_publish_fetch_tamper_and_bean_check_rollback(tmp_path):
    key = b"bundle-signing-secret"
    store = FileObjectStore(tmp_path / "bstore")
    repo = _make_bundle_repo(tmp_path / "repo")
    dest = tmp_path / "served"

    pub = publish_bundle(repo, store, key, name="prod", generation=4)
    assert pub["ok"] is True and pub["files_count"] == 2

    fet = fetch_bundle(store, key, dest, name="prod")
    assert fet["ok"] is True and fet["generation"] == 4
    fetched_main = (dest / "books" / "acme" / "main.beancount").read_text(encoding="utf-8")
    assert "document Assets:Checking" not in fetched_main
    assert 'option "documents"' not in fetched_main
    assert (dest / "books" / "acme" / "dashboards.tsx").is_file()

    # Tampered archive fails HMAC BEFORE touching dest.
    original_tar = store.get("prod.tar.gz")
    store.put("prod.tar.gz", original_tar + b"x")
    with pytest.raises(BundleSignatureError, match="HMAC"):
        fetch_bundle(store, key, dest, name="prod")
    assert (dest / "books" / "acme" / "main.beancount").read_text(encoding="utf-8") == fetched_main

    # Invalid Beancount fails bean-check in staging, leaving dest intact.
    bad_repo = _make_bundle_repo(tmp_path / "bad_repo", bad_beancount=True)
    publish_bundle(bad_repo, store, key, name="bad", generation=5)
    with pytest.raises(BundleCheckError, match="bean-check failed"):
        fetch_bundle(store, key, dest, name="bad")
    assert (dest / "books" / "acme" / "main.beancount").read_text(encoding="utf-8") == fetched_main


def test_bundle_rejects_tar_traversal_and_symlinks(tmp_path):
    key = b"bundle-signing-secret"
    store = FileObjectStore(tmp_path / "bstore")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name="../escape.beancount")
        payload = b"evil"
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    tar_bytes = buf.getvalue()
    sig = {
        "version": 1,
        "name": "evil",
        "created_at": "2026-06-01T00:00:00+00:00",
        "generation": 1,
        "tar_sha256": hashlib.sha256(tar_bytes).hexdigest(),
        "manifest_sha256": "0" * 64,
        "hmac_sha256": hmac.new(key, tar_bytes, hashlib.sha256).hexdigest(),
    }
    store.put("evil.tar.gz", tar_bytes)
    store.put("evil.sig.json", json.dumps(sig).encode("utf-8"))
    with pytest.raises(BundleSignatureError, match="unsafe path"):
        fetch_bundle(store, key, tmp_path / "dest", name="evil")


def test_bundle_cli_publish_and_fetch(tmp_path, monkeypatch, capsys):
    repo = _make_bundle_repo(tmp_path / "repo")
    store_uri = f"file://{(tmp_path / 'store').as_posix()}"
    dest = tmp_path / "dest"
    monkeypatch.setenv("BOOKBOT_BUNDLE_KEY", "bundle-cli-key")
    assert bundle_cli(["publish", "--store", store_uri, "--root", str(repo), "--name", "rel1"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert bundle_cli(["fetch", "--store", store_uri, "--name", "rel1", "--dest", str(dest)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert (dest / "books" / "acme" / "main.beancount").is_file()


def test_bundle_rejects_generation_rollback(tmp_path):
    key = b"bundle-signing-secret"
    store = FileObjectStore(tmp_path / "bstore")
    repo = _make_bundle_repo(tmp_path / "repo")
    dest = tmp_path / "served"

    publish_bundle(repo, store, key, name="gen5", generation=5)
    fet5 = fetch_bundle(store, key, dest, name="gen5")
    assert fet5["ok"] is True and fet5["generation"] == 5

    # Older signed generation MUST be rejected.
    publish_bundle(repo, store, key, name="gen4", generation=4)
    with pytest.raises(BundleSignatureError, match="rollback"):
        fetch_bundle(store, key, dest, name="gen4")

    # Signature claiming a newer generation than the signed manifest inside MUST be rejected.
    sig = json.loads(store.get("gen4.sig.json").decode("utf-8"))
    sig["generation"] = 6
    store.put("gen4.sig.json", json.dumps(sig).encode("utf-8"))
    with pytest.raises(BundleSignatureError, match="mismatch"):
        fetch_bundle(store, key, dest, name="gen4")

    # Same or higher generation succeeds.
    assert fetch_bundle(store, key, dest, name="gen5")["generation"] == 5
    publish_bundle(repo, store, key, name="gen6", generation=6)
    assert fetch_bundle(store, key, dest, name="gen6")["generation"] == 6


def test_bundle_follows_external_includes_and_rejects_escape(tmp_path):
    key = b"bundle-signing-secret"
    store = FileObjectStore(tmp_path / "bstore")
    repo = _make_bundle_repo(tmp_path / "repo")
    dest = tmp_path / "served"

    shared = repo / "shared"
    nested = shared / "nested"
    nested.mkdir(parents=True)
    (shared / "commodities.beancount").write_text(
        'include "nested/accounts.beancount"\n2026-01-01 commodity USD\n',
        encoding="utf-8",
    )
    (nested / "accounts.beancount").write_text(
        "2026-01-01 open Assets:Shared USD\n",
        encoding="utf-8",
    )
    main = repo / "books" / "acme" / "main.beancount"
    main.write_text(
        'include "../../shared/commodities.beancount"\n' + main.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    pub = publish_bundle(repo, store, key, name="inc", generation=1)
    assert pub["ok"] is True and pub["files_count"] == 4
    fet = fetch_bundle(store, key, dest, name="inc")
    assert fet["ok"] is True and fet["files_count"] == 4
    assert (dest / "shared" / "commodities.beancount").is_file()
    assert (dest / "shared" / "nested" / "accounts.beancount").is_file()

    # Include escaping repo root MUST fail closed on publish.
    outside = tmp_path / "outside.beancount"
    outside.write_text("2026-01-01 commodity EUR\n", encoding="utf-8")
    escape_repo = _make_bundle_repo(tmp_path / "escape_repo")
    esc_main = escape_repo / "books" / "acme" / "main.beancount"
    esc_main.write_text(
        'include "../../../outside.beancount"\n' + esc_main.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    with pytest.raises(BundleError, match="escapes repo root"):
        publish_bundle(escape_repo, store, key, name="esc", generation=1)


def test_bundle_tar_gz_is_deterministic(tmp_path, monkeypatch):
    import time as _time

    key = b"bundle-signing-secret"
    store1 = FileObjectStore(tmp_path / "s1")
    store2 = FileObjectStore(tmp_path / "s2")
    repo = _make_bundle_repo(tmp_path / "repo")
    fixed_now = dt.datetime(2026, 6, 1, 12, 0, 0, tzinfo=dt.UTC)

    monkeypatch.setattr(_time, "time", lambda: 1_700_000_001.0)
    publish_bundle(repo, store1, key, name="det", generation=1, now=fixed_now)
    tar1 = store1.get("det.tar.gz")

    monkeypatch.setattr(_time, "time", lambda: 1_800_000_999.0)
    publish_bundle(repo, store2, key, name="det", generation=1, now=fixed_now)
    tar2 = store2.get("det.tar.gz")

    assert tar1 == tar2
    assert tar1[:2] == b"\x1f\x8b"
    assert tar1[4:8] == b"\x00\x00\x00\x00"
