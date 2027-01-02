"""Single-writer lease backed by an HMAC-SHA256 signed ``lease.json`` with holder and generation.

  bookbot lease status  --store file:///path/to/store [--key-ref REF]
  bookbot lease take    --store file:///path/to/store --holder worker-1 [--ttl 300] [--force] [--key-ref REF]
  bookbot lease release --store file:///path/to/store --holder worker-1 [--force] [--key-ref REF]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
from typing import Any

from bookbot.storage.store import (
    ObjectStore,
    StorageError,
    StoreConflictError,
    open_store,
    resolve_hmac_key,
)

DEFAULT_LEASE_KEY = "lease.json"
DEFAULT_TTL_SECONDS = 300
LEASE_KEY_ENV = "BOOKBOT_LEASE_KEY"
LEASE_VERSION = 1


class LeaseError(StorageError):
    """A lease operation failed."""


class LeaseHeldError(LeaseError):
    """The lease is currently held by a different active holder."""


class LeaseTamperedError(LeaseError):
    """The stored lease envelope failed HMAC-SHA256 verification or schema validation."""


def _now_utc(now: dt.datetime | None = None) -> dt.datetime:
    base = now if now is not None else dt.datetime.now(dt.UTC)
    return base.replace(tzinfo=dt.UTC) if base.tzinfo is None else base.astimezone(dt.UTC)


def _canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sign(payload: dict[str, Any], key: bytes) -> str:
    return hmac.new(key, _canonical_json(payload), hashlib.sha256).hexdigest()


def _as_key_bytes(key: bytes | str) -> bytes:
    data = key if isinstance(key, bytes) else key.encode("utf-8")
    if not data:
        raise LeaseError("lease HMAC key must not be empty")
    return data


def _encode_envelope(payload: dict[str, Any], key: bytes) -> bytes:
    envelope = {
        "version": LEASE_VERSION,
        "payload": payload,
        "hmac_sha256": _sign(payload, key),
    }
    return (json.dumps(envelope, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _decode_envelope(raw: bytes, key: bytes) -> dict[str, Any]:
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise LeaseTamperedError("lease.json is not valid JSON") from None
    if not isinstance(envelope, dict) or envelope.get("version") != LEASE_VERSION:
        raise LeaseTamperedError("lease.json has unexpected version or shape")
    payload = envelope.get("payload")
    sig = envelope.get("hmac_sha256")
    if not isinstance(payload, dict) or not isinstance(sig, str) or not sig:
        raise LeaseTamperedError("lease.json is missing payload or hmac_sha256")
    expected = _sign(payload, key)
    if not hmac.compare_digest(expected.encode("ascii"), sig.encode("utf-8", "replace")):
        raise LeaseTamperedError("lease.json HMAC-SHA256 signature verification failed")
    required = ("holder", "generation", "acquired_at", "expires_at", "released")
    if not all(k in payload for k in required):
        raise LeaseTamperedError("lease.json payload is missing required fields")
    if not isinstance(payload["generation"], int) or isinstance(payload["generation"], bool) or payload["generation"] < 0:
        raise LeaseTamperedError("lease.json generation must be a non-negative integer")
    if not isinstance(payload["holder"], str) or not isinstance(payload["released"], bool):
        raise LeaseTamperedError("lease.json holder/released field has invalid type")
    return payload


def _is_active(payload: dict[str, Any] | None, current_time: dt.datetime) -> bool:
    if payload is None or payload["released"] or not payload["holder"]:
        return False
    try:
        expires = dt.datetime.fromisoformat(str(payload["expires_at"]))
    except ValueError:
        raise LeaseTamperedError("lease.json has invalid expires_at timestamp") from None
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=dt.UTC)
    return expires > current_time


def _status_dict(payload: dict[str, Any] | None, current_time: dt.datetime) -> dict[str, Any]:
    if payload is None:
        return {
            "ok": True,
            "exists": False,
            "active": False,
            "holder": "",
            "generation": 0,
            "acquired_at": "",
            "expires_at": "",
            "released": True,
        }
    active = _is_active(payload, current_time)
    return {
        "ok": True,
        "exists": True,
        "active": active,
        "holder": payload["holder"] if active else "",
        "generation": payload["generation"],
        "acquired_at": str(payload["acquired_at"]),
        "expires_at": str(payload["expires_at"]),
        "released": payload["released"],
    }


def lease_status(
    store: ObjectStore,
    key: bytes | str,
    *,
    lease_key: str = DEFAULT_LEASE_KEY,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Read, verify HMAC signature, and report the current lease status."""
    secret = _as_key_bytes(key)
    current_time = _now_utc(now)
    found = store.get_with_etag(lease_key)
    if found is None:
        return _status_dict(None, current_time)
    payload = _decode_envelope(found[0], secret)
    return _status_dict(payload, current_time)


def lease_take(
    store: ObjectStore,
    key: bytes | str,
    holder: str,
    *,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    force: bool = False,
    lease_key: str = DEFAULT_LEASE_KEY,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Acquire (or renew) the single-writer lease with monotonic generation and CAS protection."""
    clean_holder = (holder or "").strip()
    if not clean_holder:
        raise LeaseError("holder must not be empty")
    if ttl_seconds < 1:
        raise LeaseError("ttl_seconds must be at least 1")
    secret = _as_key_bytes(key)
    current_time = _now_utc(now)

    found = store.get_with_etag(lease_key)
    if found is None:
        current_payload = None
        expected_etag = None
        next_gen = 1
    else:
        raw, expected_etag = found
        current_payload = _decode_envelope(raw, secret)
        if _is_active(current_payload, current_time) and current_payload["holder"] != clean_holder and not force:
            raise LeaseHeldError(
                f"lease is actively held by {current_payload['holder']!r} "
                f"(generation {current_payload['generation']}, expires {current_payload['expires_at']})"
            )
        next_gen = current_payload["generation"] + 1

    new_payload = {
        "holder": clean_holder,
        "generation": next_gen,
        "acquired_at": current_time.isoformat(),
        "expires_at": (current_time + dt.timedelta(seconds=ttl_seconds)).isoformat(),
        "released": False,
    }
    encoded = _encode_envelope(new_payload, secret)
    try:
        store.put(
            lease_key,
            encoded,
            content_type="application/json",
            if_not_exists=current_payload is None,
            expected_etag=expected_etag,
        )
    except StoreConflictError as e:
        raise LeaseHeldError(f"concurrent lease update conflict: {e}") from None
    return _status_dict(new_payload, current_time)


def lease_release(
    store: ObjectStore,
    key: bytes | str,
    holder: str,
    *,
    force: bool = False,
    lease_key: str = DEFAULT_LEASE_KEY,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Release the single-writer lease if held by ``holder`` (or if ``force=True``)."""
    clean_holder = (holder or "").strip()
    if not clean_holder and not force:
        raise LeaseError("holder must not be empty (or pass force=True)")
    secret = _as_key_bytes(key)
    current_time = _now_utc(now)

    found = store.get_with_etag(lease_key)
    if found is None:
        return _status_dict(None, current_time)
    raw, expected_etag = found
    current_payload = _decode_envelope(raw, secret)
    if _is_active(current_payload, current_time) and current_payload["holder"] != clean_holder and not force:
        raise LeaseHeldError(
            f"lease is actively held by {current_payload['holder']!r}; refusing release by {clean_holder!r}"
        )
    new_payload = {
        "holder": "",
        "generation": current_payload["generation"],
        "acquired_at": current_payload["acquired_at"],
        "expires_at": current_time.isoformat(),
        "released": True,
    }
    encoded = _encode_envelope(new_payload, secret)
    try:
        store.put(
            lease_key,
            encoded,
            content_type="application/json",
            expected_etag=expected_etag,
        )
    except StoreConflictError as e:
        raise LeaseHeldError(f"concurrent lease update conflict: {e}") from None
    return _status_dict(new_payload, current_time)


def main(argv: list[str] | None = None) -> int:
    """`bookbot lease status|take|release` CLI entry point."""
    ap = argparse.ArgumentParser(
        prog="bookbot lease",
        allow_abbrev=False,
        description="Manage the HMAC-SHA256 signed single-writer lease.",
    )
    sub = ap.add_subparsers(dest="action", required=True)
    for action in ("status", "take", "release"):
        p = sub.add_parser(action, allow_abbrev=False)
        p.add_argument("--store", required=True, help="Store URI (file:///path or s3://bucket[/prefix]).")
        p.add_argument("--key-ref", default="", help=f"Secret ref for HMAC key (default env: {LEASE_KEY_ENV}).")
        p.add_argument("--lease-key", default=DEFAULT_LEASE_KEY, help="Object key (default: %(default)s).")
        if action in ("take", "release"):
            p.add_argument("--holder", default="", help="Lease holder identifier.")
            p.add_argument("--force", action="store_true", help="Override an active lease held by another writer.")
        if action == "take":
            p.add_argument("--ttl", type=int, default=DEFAULT_TTL_SECONDS,
                           help="Lease TTL in seconds (default: %(default)s).")
    args = ap.parse_args(argv)
    try:
        store = open_store(args.store)
        key = resolve_hmac_key(key_ref=args.key_ref, env_var=LEASE_KEY_ENV)
        if args.action == "status":
            result = lease_status(store, key, lease_key=args.lease_key)
        elif args.action == "take":
            result = lease_take(store, key, args.holder, ttl_seconds=args.ttl, force=args.force,
                                lease_key=args.lease_key)
        else:
            result = lease_release(store, key, args.holder, force=args.force, lease_key=args.lease_key)
    except (StorageError, OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0
