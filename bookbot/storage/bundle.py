"""Signed ledger bundle replication (``bookbot bundle publish|fetch``).

Bundles contain ``.beancount`` files (with ``document`` directives and ``option "documents"`` stripped so
hosted read-only servers never fail on missing attachment directories) plus ``dashboards.tsx`` files, packaged
in a deterministic ``tar.gz`` with an HMAC-SHA256 signature envelope and SHA-256 manifest verification.
Fetch validates the HMAC before decompression, extracts into a same-filesystem staging dir, runs ``bean-check``,
and atomically replaces files via ``os.replace``.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import glob
import gzip
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from bookbot.config import load_books
from bookbot.storage.store import ObjectStore, StorageError, open_store, resolve_hmac_key

BUNDLE_KEY_ENV = "BOOKBOT_BUNDLE_KEY"
BUNDLE_VERSION = 1
MAX_BUNDLE_BYTES = 100 * 1024 * 1024  # 100 MB compressed or decompressed cap
MANIFEST_NAME = "manifest.json"
LOCAL_MANIFEST_NAME = ".bundle-manifest.json"
_SKIP_DIRS = frozenset({".git", ".ingest", ".bookbot", "__pycache__", "node_modules"})

_DOC_DIRECTIVE = re.compile(r"^\d{4}-\d{2}-\d{2}\s+document(?:\s|$)")
_DOC_OPTION = re.compile(r'^option\s+"documents"\s+"[^"]*"\s*$')
_INDENTED_META = re.compile(r"^[ \t]+\S")
_INCLUDE_DIRECTIVE = re.compile(r'^\s*include\s+"((?:[^"\\]|\\.)*)"\s*(?:;.*)?$')


class BundleError(StorageError):
    """A bundle operation failed."""


class BundleSignatureError(BundleError):
    """Bundle HMAC-SHA256 signature or integrity check failed."""


class BundleCheckError(BundleError):
    """Bundle contents failed ``bean-check`` verification."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _as_key_bytes(key: bytes | str) -> bytes:
    data = key if isinstance(key, bytes) else key.encode("utf-8")
    if not data:
        raise BundleError("bundle HMAC key must not be empty")
    return data


def _hmac_hex(data: bytes, key: bytes) -> str:
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def _safe_rel(name: str) -> str:
    if not name or "\x00" in name or "\\" in name or name.startswith("/"):
        raise BundleSignatureError(f"unsafe path in bundle: {name!r}")
    parts = PurePosixPath(name).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise BundleSignatureError(f"unsafe path in bundle: {name!r}")
    return "/".join(parts)


def strip_document_directives(text: str) -> str:
    """Strip ``YYYY-MM-DD document ...`` directives (with indented metadata) and ``option "documents"`` lines."""
    out: list[str] = []
    skipping_meta = False
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if skipping_meta:
            if _INDENTED_META.match(stripped):
                continue
            skipping_meta = False
        if _DOC_OPTION.match(stripped):
            continue
        if _DOC_DIRECTIVE.match(stripped):
            skipping_meta = True
            continue
        out.append(line)
    return "".join(out)


def _collect_bundle_files(root: Path, book_ids: Sequence[str] | None) -> tuple[dict[str, bytes], dict[str, str]]:
    books_cfg = load_books(root)
    repo_root = books_cfg.root.resolve()
    if book_ids:
        selected = [books_cfg[bid] for bid in book_ids]
    else:
        selected = list(books_cfg.books.values())
    if not selected:
        raise BundleError("no books selected for bundle")

    scan_dirs: set[Path] = set()
    mains: dict[str, str] = {}
    for book in selected:
        mains[book.id] = PurePosixPath(book.main).as_posix()
        for folder in (book.ledger_path, book.main_path.parent):
            resolved = folder.resolve()
            if not resolved.is_relative_to(repo_root):
                raise BundleError(f"book {book.id!r} path escapes repo root")
            if resolved.is_dir():
                scan_dirs.add(resolved)

    files: dict[str, bytes] = {}
    include_queue: list[Path] = []
    scanned_includes: set[Path] = set()

    def _add_file(path: Path, *, allow_non_beancount: bool = False) -> None:
        if path.is_symlink() or not path.is_file():
            return
        resolved = path.resolve()
        if not resolved.is_relative_to(repo_root):
            return
        rel = resolved.relative_to(repo_root).as_posix()
        if any(part in _SKIP_DIRS for part in PurePosixPath(rel).parts):
            return
        if rel in files:
            return
        if path.suffix == ".beancount" or allow_non_beancount:
            text = path.read_text(encoding="utf-8")
            files[rel] = strip_document_directives(text).encode("utf-8")
            if resolved not in scanned_includes:
                include_queue.append(resolved)
        elif path.name == "dashboards.tsx":
            files[rel] = path.read_bytes()

    for scan_dir in sorted(scan_dirs):
        for current_root, dirnames, filenames in os.walk(scan_dir):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
            cur = Path(current_root)
            for fname in sorted(filenames):
                if fname.endswith(".beancount") or fname == "dashboards.tsx":
                    _add_file(cur / fname)

    root_dash = repo_root / "dashboards.tsx"
    if root_dash.is_file():
        _add_file(root_dash)

    # Recursively follow Beancount `include` directives, including files outside the book folders.
    while include_queue:
        current = include_queue.pop(0)
        if current in scanned_includes:
            continue
        scanned_includes.add(current)
        raw_text = current.read_text(encoding="utf-8")
        for line in raw_text.splitlines():
            match = _INCLUDE_DIRECTIVE.match(line)
            if not match:
                continue
            pattern = match.group(1).replace('\\"', '"').replace("\\\\", "\\")
            if os.path.isabs(pattern):
                raise BundleError(f"absolute include path is not allowed in bundle: {pattern!r}")
            search = os.path.join(str(current.parent), pattern)
            for matched in sorted(glob.glob(search, recursive=True)):
                candidate = Path(matched)
                if candidate.is_symlink():
                    raise BundleError(f"included file must not be a symlink: {candidate}")
                resolved = candidate.resolve()
                if not resolved.is_relative_to(repo_root):
                    raise BundleError(f"included file escapes repo root: {pattern!r}")
                rel = resolved.relative_to(repo_root).as_posix()
                if any(part in _SKIP_DIRS for part in PurePosixPath(rel).parts):
                    raise BundleError(f"included file is in a skipped directory: {rel!r}")
                if resolved.is_file():
                    _add_file(candidate, allow_non_beancount=True)

    for book in selected:
        main_rel = mains[book.id]
        if main_rel not in files:
            raise BundleError(f"main file {main_rel!r} for book {book.id!r} was not collected")

    return files, mains


def _build_tar_gz(manifest_bytes: bytes, files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with (
        gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tf,
    ):
        all_members: list[tuple[str, bytes]] = [(MANIFEST_NAME, manifest_bytes)]
        all_members.extend(sorted(files.items()))
        for member_name, content in all_members:
            info = tarfile.TarInfo(name=member_name)
            info.size = len(content)
            info.mode = 0o644
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            info.type = tarfile.REGTYPE
            tf.addfile(info, io.BytesIO(content))
    return buf.getvalue()


def publish_bundle(
    root: Path | str,
    store: ObjectStore,
    key: bytes | str,
    *,
    name: str = "latest",
    books: Sequence[str] | None = None,
    generation: int = 0,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Build a deterministic signed ``tar.gz`` bundle and upload it with ``<name>.sig.json``."""
    secret = _as_key_bytes(key)
    if not name or "/" in name or "\\" in name or ".." in name:
        raise BundleError(f"invalid bundle name: {name!r}")
    files, mains = _collect_bundle_files(Path(root), books)
    created_at = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC).isoformat()
    manifest = {
        "version": BUNDLE_VERSION,
        "created_at": created_at,
        "generation": generation,
        "mains": dict(sorted(mains.items())),
        "files": {rel: _sha256(content) for rel, content in sorted(files.items())},
    }
    manifest_bytes = (json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    tar_bytes = _build_tar_gz(manifest_bytes, files)
    if len(tar_bytes) > MAX_BUNDLE_BYTES:
        raise BundleError(f"bundle exceeds {MAX_BUNDLE_BYTES} byte limit")

    tar_sha = _sha256(tar_bytes)
    manifest_sha = _sha256(manifest_bytes)
    sig_hex = _hmac_hex(tar_bytes, secret)
    sig_doc = {
        "version": BUNDLE_VERSION,
        "name": name,
        "created_at": created_at,
        "generation": generation,
        "tar_sha256": tar_sha,
        "manifest_sha256": manifest_sha,
        "hmac_sha256": sig_hex,
    }
    sig_bytes = (json.dumps(sig_doc, sort_keys=True, indent=2) + "\n").encode("utf-8")

    store.put(f"{name}.tar.gz", tar_bytes, content_type="application/gzip")
    store.put(f"{name}.sig.json", sig_bytes, content_type="application/json")
    return {
        "ok": True,
        "name": name,
        "generation": generation,
        "files_count": len(files),
        "tar_bytes": len(tar_bytes),
        "tar_sha256": tar_sha,
        "manifest_sha256": manifest_sha,
        "hmac_sha256": sig_hex,
        "mains": dict(sorted(mains.items())),
    }


def _extract_verified_tar(tar_bytes: bytes, stage_dir: Path) -> set[str]:
    extracted: set[str] = set()
    total_size = 0
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile() or member.issym() or member.islnk():
                raise BundleSignatureError(f"bundle contains non-regular tar member: {member.name!r}")
            rel = _safe_rel(member.name)
            if rel in extracted:
                raise BundleSignatureError(f"bundle contains duplicate tar member: {rel!r}")
            if member.size < 0 or total_size + member.size > MAX_BUNDLE_BYTES:
                raise BundleSignatureError("bundle decompressed size exceeded safety limit")
            total_size += member.size
            stream = tf.extractfile(member)
            if stream is None:
                raise BundleSignatureError(f"cannot read tar member: {rel!r}")
            content = stream.read(member.size + 1)
            if len(content) != member.size:
                raise BundleSignatureError(f"truncated tar member: {rel!r}")
            target = (stage_dir / rel).resolve()
            if not target.is_relative_to(stage_dir.resolve()):
                raise BundleSignatureError(f"tar member escapes staging dir: {rel!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            extracted.add(rel)
    return extracted


def _parse_generation(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BundleSignatureError(f"{label} has invalid generation: {value!r}")
    return value


def _load_previous_manifest(dest_dir: Path) -> tuple[set[str], int | None]:
    manifest_path = dest_dir / LOCAL_MANIFEST_NAME
    if not manifest_path.is_file():
        return set(), None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        raise BundleSignatureError(f"installed bundle manifest is unreadable or invalid: {e}") from None
    if not isinstance(data, dict):
        raise BundleSignatureError("installed bundle manifest must be a JSON object")
    prev_gen = _parse_generation(data.get("generation"), "installed bundle manifest")
    files = data.get("files")
    prev_files = {str(k) for k in files} if isinstance(files, dict) else set()
    return prev_files, prev_gen


def fetch_bundle(
    store: ObjectStore,
    key: bytes | str,
    dest: Path | str,
    *,
    name: str = "latest",
) -> dict[str, Any]:
    """Fetch, verify HMAC/manifest, run ``bean-check`` in staging, and atomically replace files in ``dest``."""
    from bookbot.checks import load_uncached

    secret = _as_key_bytes(key)
    if not name or "/" in name or "\\" in name or ".." in name:
        raise BundleError(f"invalid bundle name: {name!r}")

    sig_bytes = store.get(f"{name}.sig.json")
    if sig_bytes is None:
        raise BundleError(f"bundle signature {name}.sig.json not found")
    tar_bytes = store.get(f"{name}.tar.gz")
    if tar_bytes is None:
        raise BundleError(f"bundle archive {name}.tar.gz not found")
    if len(tar_bytes) > MAX_BUNDLE_BYTES:
        raise BundleSignatureError("bundle archive exceeds size limit")

    try:
        sig = json.loads(sig_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise BundleSignatureError("bundle signature file is not valid JSON") from None
    if not isinstance(sig, dict) or sig.get("version") != BUNDLE_VERSION:
        raise BundleSignatureError("bundle signature has invalid version or shape")

    expected_hmac = str(sig.get("hmac_sha256") or "")
    expected_tar_sha = str(sig.get("tar_sha256") or "")
    expected_manifest_sha = str(sig.get("manifest_sha256") or "")
    if not expected_hmac or not expected_tar_sha or not expected_manifest_sha:
        raise BundleSignatureError("bundle signature is missing required digest fields")
    sig_gen = _parse_generation(sig.get("generation"), "bundle signature")

    dest_dir = Path(dest).resolve()
    previous_files, prev_gen = _load_previous_manifest(dest_dir)
    if prev_gen is not None and sig_gen < prev_gen:
        raise BundleSignatureError(
            f"bundle generation rollback refused: incoming {sig_gen} < installed {prev_gen}"
        )

    # Verify HMAC and SHA-256 BEFORE decompressing.
    actual_hmac = _hmac_hex(tar_bytes, secret)
    if not hmac.compare_digest(actual_hmac.encode("ascii"), expected_hmac.encode("utf-8", "replace")):
        raise BundleSignatureError("bundle HMAC-SHA256 verification failed")
    actual_tar_sha = _sha256(tar_bytes)
    if not hmac.compare_digest(actual_tar_sha.encode("ascii"), expected_tar_sha.encode("utf-8", "replace")):
        raise BundleSignatureError("bundle tar SHA-256 mismatch")

    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(dir=dest_dir.parent, prefix=".bundle-stage-"))
    try:
        try:
            extracted = _extract_verified_tar(tar_bytes, stage_dir)
        except tarfile.TarError as e:
            raise BundleSignatureError(f"corrupt bundle tar archive: {type(e).__name__}") from None

        if MANIFEST_NAME not in extracted:
            raise BundleSignatureError("bundle is missing manifest.json")
        manifest_bytes = (stage_dir / MANIFEST_NAME).read_bytes()
        if not hmac.compare_digest(_sha256(manifest_bytes).encode("ascii"),
                                   expected_manifest_sha.encode("utf-8", "replace")):
            raise BundleSignatureError("bundle manifest.json SHA-256 mismatch")

        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BundleSignatureError("bundle manifest.json is not valid JSON") from None
        if not isinstance(manifest, dict) or manifest.get("version") != BUNDLE_VERSION:
            raise BundleSignatureError("bundle manifest.json has invalid version or shape")
        manifest_gen = _parse_generation(manifest.get("generation"), "bundle manifest.json")
        if manifest_gen != sig_gen:
            raise BundleSignatureError(
                f"bundle generation mismatch between signature ({sig_gen}) and manifest ({manifest_gen})"
            )
        if prev_gen is not None and manifest_gen < prev_gen:
            raise BundleSignatureError(
                f"bundle generation rollback refused: incoming {manifest_gen} < installed {prev_gen}"
            )

        manifest_files = manifest.get("files")
        mains = manifest.get("mains")
        if not isinstance(manifest_files, dict) or not isinstance(mains, dict) or not mains:
            raise BundleSignatureError("bundle manifest.json is missing files or mains mapping")

        expected_rels: set[str] = set()
        for rel_raw, expected_hash in manifest_files.items():
            rel = _safe_rel(str(rel_raw))
            if rel == MANIFEST_NAME:
                raise BundleSignatureError("manifest.json must not list itself")
            expected_rels.add(rel)
            file_path = stage_dir / rel
            if not file_path.is_file():
                raise BundleSignatureError(f"bundle is missing file listed in manifest: {rel}")
            actual_hash = _sha256(file_path.read_bytes())
            if not hmac.compare_digest(actual_hash.encode("ascii"), str(expected_hash).encode("utf-8", "replace")):
                raise BundleSignatureError(f"SHA-256 mismatch for bundle file: {rel}")

        extra_files = extracted - expected_rels - {MANIFEST_NAME}
        if extra_files:
            raise BundleSignatureError(f"bundle contains unlisted file(s): {', '.join(sorted(extra_files))}")

        # Run bean-check on every main file in staging before touching dest.
        for book_id, main_raw in sorted(mains.items()):
            main_rel = _safe_rel(str(main_raw))
            if main_rel not in expected_rels:
                raise BundleCheckError(f"main file {main_rel!r} for book {book_id!r} missing from bundle")
            _entries, errors, _options = load_uncached(str(stage_dir / main_rel))
            if errors:
                first = getattr(errors[0], "message", str(errors[0]))
                raise BundleCheckError(
                    f"bean-check failed for book {book_id!r} ({len(errors)} error(s)): {first}"
                )

        # Atomically replace verified files into dest.
        dest_dir.mkdir(parents=True, exist_ok=True)
        for rel in sorted(expected_rels):
            target = dest_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage_dir / rel, target)

        # Clean up files previously managed by an earlier bundle that are no longer present.
        for stale in sorted(previous_files - expected_rels):
            with contextlib.suppress(ValueError, BundleSignatureError):
                stale_rel = _safe_rel(stale)
                stale_path = (dest_dir / stale_rel).resolve()
                if stale_path.is_relative_to(dest_dir) and stale_path.is_file():
                    stale_path.unlink()

        os.replace(stage_dir / MANIFEST_NAME, dest_dir / LOCAL_MANIFEST_NAME)
        return {
            "ok": True,
            "name": name,
            "generation": manifest_gen,
            "files_count": len(expected_rels),
            "tar_sha256": actual_tar_sha,
            "manifest_sha256": expected_manifest_sha,
            "mains": dict(sorted(mains.items())),
            "dest": str(dest_dir),
        }
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    """`bookbot bundle publish|fetch` CLI entry point."""
    ap = argparse.ArgumentParser(
        prog="bookbot bundle",
        allow_abbrev=False,
        description="Publish or fetch HMAC-SHA256 signed ledger bundles.",
    )
    sub = ap.add_subparsers(dest="action", required=True)
    pub = sub.add_parser("publish", allow_abbrev=False)
    pub.add_argument("--store", required=True, help="Store URI (file:///path or s3://bucket[/prefix]).")
    pub.add_argument("--key-ref", default="", help=f"Secret ref for HMAC key (default env: {BUNDLE_KEY_ENV}).")
    pub.add_argument("--name", default="latest", help="Bundle name (default: %(default)s).")
    pub.add_argument("--root", default=".", help="Repo root containing books.yaml (default: current dir).")
    pub.add_argument("--book", action="append", default=[], help="Restrict to specific book id (repeatable).")
    pub.add_argument("--generation", type=int, default=0, help="Lease generation metadata (default: 0).")

    fet = sub.add_parser("fetch", allow_abbrev=False)
    fet.add_argument("--store", required=True, help="Store URI (file:///path or s3://bucket[/prefix]).")
    fet.add_argument("--key-ref", default="", help=f"Secret ref for HMAC key (default env: {BUNDLE_KEY_ENV}).")
    fet.add_argument("--name", default="latest", help="Bundle name (default: %(default)s).")
    fet.add_argument("--dest", required=True, help="Destination directory for verified bundle contents.")

    args = ap.parse_args(argv)
    try:
        store = open_store(args.store)
        key = resolve_hmac_key(key_ref=args.key_ref, env_var=BUNDLE_KEY_ENV)
        if args.action == "publish":
            result = publish_bundle(
                args.root,
                store,
                key,
                name=args.name,
                books=args.book or None,
                generation=args.generation,
            )
        else:
            result = fetch_bundle(store, key, args.dest, name=args.name)
    except (StorageError, OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0
