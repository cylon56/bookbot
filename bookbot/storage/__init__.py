"""Single-writer lease and signed bundle replication storage backends."""

from bookbot.storage.bundle import (
    BundleCheckError,
    BundleError,
    BundleSignatureError,
    fetch_bundle,
    publish_bundle,
    strip_document_directives,
)
from bookbot.storage.lease import (
    LeaseError,
    LeaseHeldError,
    LeaseTamperedError,
    lease_release,
    lease_status,
    lease_take,
)
from bookbot.storage.store import (
    FileObjectStore,
    ObjectStore,
    S3ObjectStore,
    StorageError,
    StoreConflictError,
    open_store,
    resolve_hmac_key,
)

__all__ = [
    "BundleCheckError",
    "BundleError",
    "BundleSignatureError",
    "FileObjectStore",
    "LeaseError",
    "LeaseHeldError",
    "LeaseTamperedError",
    "ObjectStore",
    "S3ObjectStore",
    "StorageError",
    "StoreConflictError",
    "fetch_bundle",
    "lease_release",
    "lease_status",
    "lease_take",
    "open_store",
    "publish_bundle",
    "resolve_hmac_key",
    "strip_document_directives",
]
