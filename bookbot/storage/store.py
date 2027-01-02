"""Pluggable object store for leases and signed bundles: local ``file://`` and lazy-imported ``s3://``."""

from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

from bookbot import platform


class StorageError(Exception):
    """A storage operation failed."""


class StoreConflictError(StorageError):
    """A compare-and-swap (CAS) write conflicted with a concurrent update."""


class ObjectStore(Protocol):
    """Minimal key/value object store supporting optional ETag compare-and-swap."""

    def get(self, key: str) -> bytes | None: ...

    def get_with_etag(self, key: str) -> tuple[bytes, str] | None: ...

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        if_not_exists: bool = False,
        expected_etag: str | None = None,
    ) -> str: ...

    def delete(self, key: str) -> None: ...


def validate_object_key(key: str) -> str:
    """Validate and normalize a relative POSIX object key."""
    if not key or "\x00" in key or "\\" in key:
        raise StorageError(f"invalid object key: {key!r}")
    if key.startswith("/"):
        raise StorageError(f"object key must be relative: {key!r}")
    parts = PurePosixPath(key).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise StorageError(f"invalid object key: {key!r}")
    return "/".join(parts)


def _etag(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FileObjectStore:
    """Local filesystem object store with lock-protected compare-and-swap writes."""

    def __init__(self, base_dir: Path | str) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.base_dir / ".store.lock"

    def _path(self, key: str) -> Path:
        rel = validate_object_key(key)
        target = (self.base_dir / rel).resolve()
        if not target.is_relative_to(self.base_dir):
            raise StorageError(f"object key escapes store root: {key!r}")
        return target

    @contextlib.contextmanager
    def _locked(self):
        self.base_dir.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+", encoding="utf-8", newline="\n") as fh:
            platform.acquire_lock(fh, "storage store lock", blocking=True)
            try:
                yield
            finally:
                platform.release_lock(fh)

    def get(self, key: str) -> bytes | None:
        got = self.get_with_etag(key)
        return got[0] if got is not None else None

    def get_with_etag(self, key: str) -> tuple[bytes, str] | None:
        target = self._path(key)
        if not target.is_file():
            return None
        data = target.read_bytes()
        return data, _etag(data)

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        if_not_exists: bool = False,
        expected_etag: str | None = None,
    ) -> str:
        del content_type
        target = self._path(key)
        with self._locked():
            if if_not_exists and target.exists():
                raise StoreConflictError(f"object {key!r} already exists")
            if expected_etag is not None:
                if not target.is_file():
                    raise StoreConflictError(f"object {key!r} missing during conditional write")
                current_etag = _etag(target.read_bytes())
                if current_etag != expected_etag:
                    raise StoreConflictError(f"object {key!r} etag mismatch")
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                platform.replace(tmp_name, target)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                raise
        return _etag(data)

    def delete(self, key: str) -> None:
        target = self._path(key)
        with self._locked():
            target.unlink(missing_ok=True)


def _is_not_found(exc: Exception) -> bool:
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        code = str(resp.get("Error", {}).get("Code", ""))
        status = resp.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in ("NoSuchKey", "404", "NotFound") or status == 404:
            return True
    return False


def _is_conflict(exc: Exception) -> bool:
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        code = str(resp.get("Error", {}).get("Code", ""))
        status = resp.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in ("PreconditionFailed", "ConditionalRequestConflict") or status in (409, 412):
            return True
    return False


class S3ObjectStore:
    """S3-compatible object store using a lazy ``boto3`` import (or an injected client)."""

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        *,
        endpoint_url: str | None = None,
        region: str | None = None,
        client: Any = None,
    ) -> None:
        if not bucket.strip():
            raise StorageError("S3 bucket name must not be empty")
        self.bucket = bucket.strip()
        self.prefix = prefix.strip("/")
        if client is not None:
            self.client = client
        else:
            try:
                import boto3  # type: ignore[import-not-found]
            except ImportError as e:
                raise StorageError("boto3 is required for s3:// stores (install boto3)") from e
            kwargs: dict[str, Any] = {}
            if endpoint_url:
                kwargs["endpoint_url"] = endpoint_url
            if region:
                kwargs["region_name"] = region
            self.client = boto3.client("s3", **kwargs)

    def _full_key(self, key: str) -> str:
        rel = validate_object_key(key)
        return f"{self.prefix}/{rel}" if self.prefix else rel

    def get(self, key: str) -> bytes | None:
        got = self.get_with_etag(key)
        return got[0] if got is not None else None

    def get_with_etag(self, key: str) -> tuple[bytes, str] | None:
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=self._full_key(key))
        except Exception as e:  # noqa: BLE001
            if _is_not_found(e):
                return None
            raise StorageError(f"S3 get failed for {key!r}: {type(e).__name__}") from None
        body = resp["Body"].read()
        etag = str(resp.get("ETag", "")).strip('"') or _etag(body)
        return body, etag

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        if_not_exists: bool = False,
        expected_etag: str | None = None,
    ) -> str:
        kwargs: dict[str, Any] = {
            "Bucket": self.bucket,
            "Key": self._full_key(key),
            "Body": data,
            "ContentType": content_type,
        }
        if if_not_exists:
            kwargs["IfNoneMatch"] = "*"
        elif expected_etag is not None:
            kwargs["IfMatch"] = expected_etag
        try:
            resp = self.client.put_object(**kwargs)
        except Exception as e:  # noqa: BLE001
            if _is_conflict(e):
                raise StoreConflictError(f"S3 conditional put conflicted for {key!r}") from None
            raise StorageError(f"S3 put failed for {key!r}: {type(e).__name__}") from None
        return str((resp or {}).get("ETag", "")).strip('"') or _etag(data)

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self._full_key(key))
        except Exception as e:  # noqa: BLE001
            if not _is_not_found(e):
                raise StorageError(f"S3 delete failed for {key!r}: {type(e).__name__}") from None


def open_store(uri: str, *, s3_client: Any = None, endpoint_url: str | None = None,
               region: str | None = None) -> ObjectStore:
    """Open a ``file://`` (or local path) or ``s3://bucket[/prefix]`` object store."""
    raw = (uri or "").strip()
    if not raw:
        raise StorageError("store URI must not be empty")
    parsed = urlsplit(raw)
    if parsed.scheme == "s3":
        if not parsed.netloc:
            raise StorageError(f"invalid s3:// URI (missing bucket): {uri!r}")
        return S3ObjectStore(
            parsed.netloc,
            prefix=parsed.path.lstrip("/"),
            endpoint_url=endpoint_url,
            region=region,
            client=s3_client,
        )
    if parsed.scheme == "file":
        if parsed.netloc and parsed.netloc != "localhost":
            raise StorageError(f"unsupported file:// host: {parsed.netloc!r}")
        return FileObjectStore(unquote(parsed.path))
    if not parsed.scheme:
        return FileObjectStore(raw)
    raise StorageError(f"unsupported store URI scheme: {parsed.scheme!r} (expected file:// or s3://)")


def resolve_hmac_key(
    key: bytes | str | None = None,
    *,
    key_ref: str = "",
    env_var: str,
    env: Mapping[str, str] | None = None,
) -> bytes:
    """Resolve an HMAC signing key from explicit bytes/str, a secret reference, or an env variable."""
    if key is not None:
        data = key if isinstance(key, bytes) else key.encode("utf-8")
        if not data:
            raise StorageError("HMAC signing key must not be empty")
        return data
    source = os.environ if env is None else env
    if key_ref:
        from bookbot.connectors import secrets

        try:
            resolved = secrets.resolve(key_ref, env=source)
        except secrets.SecretError as e:
            raise StorageError(f"cannot resolve HMAC key {key_ref!r}: {e}") from None
        return resolved.encode("utf-8")
    env_val = (source.get(env_var) or "").strip()
    if not env_val:
        raise StorageError(f"missing HMAC signing key (pass --key-ref or set {env_var})")
    return env_val.encode("utf-8")
