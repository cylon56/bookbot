"""Multi-book role/entity-scoped WSGI gateway and mobile inbox drop (`bookbot serve`).

Mounts all books from ``books.yaml`` via Fava's ``create_app(..., read_only=True, poll_watcher=True)`` behind the
same wall as the household server (``clean_path``, ``blocked``, ``_escape_texts``, ``_file_headers``,
``_safe_headers``, ``FAVA_POLICY``).

In ``cloudflare-access`` mode:
  - Verifies ``Cf-Access-Jwt-Assertion`` on every request against ``hosting.access`` (UI audience, distinct from MCP).
  - Resolves identity (``email`` or ``common_name``) against ``hosting.users_file`` (RBAC + entity list).
  - Enforces ``user.allows_book(book_id)`` on ``/<book_slug>/*`` and blocks Fava's interactive query routes
    (``/<book>/query/``, ``/<book>/api/query``, ``/<book>/download-query/``) for viewer-only users. The
    ``/<book>/extension/FavaDashboards/query`` endpoint remains accessible on authorized books (read-only,
    book-scoped) so starter dashboards continue to load for viewers.
  - Issues ``__Host-bookbot_session`` (``Secure; HttpOnly; SameSite=Lax; Path=/``) bound to the authenticated identity.
  - Provides ``POST /_bookbot/inbox/upload`` for ``bookkeeper``/``owner`` roles with magic-byte verification of PDF,
    ZIP, CSV, OFX, QIF, PNG, and JPEG up to 25 MB, stored mode ``0600`` in ``<state_dir>/inbox/<yyyy-mm>/`` with
    SHA-256 deduplication.

In ``local`` mode:
  - Serves all books read-only on loopback only, enforcing local ``Host`` and rejecting proxy headers.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, quote, urlsplit

from bookbot import __version__, platform
from bookbot.auth.access import ACCESS_JWT_HEADER, AccessConfigError, AccessError, AccessVerifier
from bookbot.auth.users import User, UserDirectory
from bookbot.config import ConfigError, find_root, load_books
from bookbot.fava import guard
from bookbot.fava.household_wsgi import (
    CSRF_HEADER,
    FAVA_POLICY,
    FILE_PAGES,
    PREFIX,
    _escape_texts,
    _file_headers,
    _Request,
    _safe_headers,
    _use_public_slugs,
    blocked,
    clean_path,
)
from bookbot.generated import ignored_folder

if TYPE_CHECKING:
    from flask import Flask, Request, Response

log = logging.getLogger("bookbot.web_gateway")

SESSION_COOKIE = "__Host-bookbot_session"
SESSION_SECONDS = 12 * 3600
SESSIONS_MAX = 256
INBOX_UPLOAD_MAX = 25 * 1024 * 1024  # 25 MB
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})

_EXT_TO_KIND: dict[str, str] = {
    ".pdf": "pdf",
    ".zip": "zip",
    ".csv": "csv",
    ".ofx": "ofx",
    ".qfx": "ofx",
    ".qbo": "ofx",
    ".qif": "qif",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
}
_KIND_EXT: dict[str, str] = {
    "pdf": "pdf",
    "zip": "zip",
    "csv": "csv",
    "ofx": "ofx",
    "qif": "qif",
    "png": "png",
    "jpeg": "jpg",
}
_HTML_LIKE_PREFIXES = (b"<!doctype", b"<html", b"<svg", b"<script", b"<?xml", b"#!")


class UploadError(ValueError):
    """An inbox upload failed validation."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class _WebSession:
    id: str
    identity: str
    csrf: str
    used: float


def _json_response(data: dict[str, Any], status: int = 200) -> Response:
    from flask import Response

    resp = Response(json.dumps(data, ensure_ascii=True), status, content_type="application/json; charset=utf-8")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _error(code: str, message: str, status: int) -> Response:
    return _json_response({"ok": False, "code": code, "error": message}, status)


def _normalize_host(value: str) -> str:
    return guard.hostname(value.strip()).strip("[]").lower()


def _origin_host(origin: str) -> str:
    if not origin:
        return ""
    parts = urlsplit(origin.strip())
    return (parts.hostname or "").lower()


def _is_loopback(host: str) -> bool:
    return host.strip().lower() in LOOPBACK_HOSTS


# Inbox magic-byte validation & storage


def _looks_html_or_script(raw: bytes) -> bool:
    head = raw.lstrip(b"\xef\xbb\xbf \t\r\n")[:64].lower()
    if any(head.startswith(prefix) for prefix in _HTML_LIKE_PREFIXES):
        # Allow OFX XML headers like <?OFX ...>, handled separately before CSV fallback.
        if head.startswith(b"<?xml") and (b"<ofx" in raw[:2048].lower() or b"<?ofx" in raw[:2048].lower()):
            return False
        return True
    return False


def detect_inbox_kind(data: bytes, filename: str = "") -> str:
    """Validate and identify an inbox upload strictly by magic bytes/content structure.

    Accepts PDF, ZIP, CSV, OFX, QIF, PNG, and JPEG only. If ``filename`` is supplied with a recognized or
    unrecognized extension, rejects mismatches against the detected content type.
    """
    if not data:
        raise UploadError("Uploaded file is empty.", 400)
    if len(data) > INBOX_UPLOAD_MAX:
        raise UploadError(f"Uploaded file exceeds the {INBOX_UPLOAD_MAX // (1024 * 1024)} MB limit.", 413)

    detected = ""
    if data.startswith(b"%PDF-"):
        detected = "pdf"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        detected = "jpeg"
    elif data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        detected = "zip"
    else:
        if b"\x00" in data[:8192]:
            raise UploadError("Unsupported binary file type.", 415)
        if _looks_html_or_script(data):
            raise UploadError("Unsupported file type (HTML, SVG, XML, or script files are rejected).", 415)
        head_bytes = data[:4096]
        text_head: str | None = None
        for enc in ("utf-8-sig", "latin-1"):
            with contextlib.suppress(UnicodeDecodeError):
                text_head = head_bytes.decode(enc)
                break
        if text_head is None:
            raise UploadError("Unsupported file encoding.", 415)
        stripped = text_head.lstrip()
        upper_head = stripped[:2048].upper()
        if stripped.upper().startswith("OFXHEADER:") or "<OFX>" in upper_head or "<?OFX" in upper_head:
            detected = "ofx"
        elif stripped.upper().startswith(("!TYPE:", "!ACCOUNT", "!OPTION:")):
            detected = "qif"
        else:
            try:
                full_text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise UploadError("Unsupported file type.", 415) from None
            if any(ord(ch) < 32 and ch not in ("\r", "\n", "\t") for ch in full_text[:8192]):
                raise UploadError("Unsupported file type.", 415)
            if full_text.lstrip().startswith("<"):
                raise UploadError("Unsupported file type.", 415)
            sample_lines = [line for line in full_text.splitlines() if line.strip()][:20]
            if not sample_lines or not any("," in line for line in sample_lines):
                raise UploadError("Unsupported file type (expected PDF, ZIP, CSV, OFX, QIF, PNG, or JPEG).", 415)
            try:
                rows = list(csv.reader(sample_lines))
            except csv.Error:
                raise UploadError("File is not valid CSV.", 415) from None
            if not rows or max(len(r) for r in rows) < 2:
                raise UploadError("File is not valid CSV.", 415)
            detected = "csv"

    clean_name = filename.strip()
    if clean_name:
        ext = Path(clean_name).suffix.lower()
        if ext:
            expected = _EXT_TO_KIND.get(ext)
            if expected is None or expected != detected:
                raise UploadError(
                    f"File extension {ext!r} does not match detected content type {detected!r}.",
                    415,
                )
    return detected


def _ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path


def store_inbox_upload(
    state_dir: Path,
    data: bytes,
    *,
    filename: str = "",
    now: dt.datetime | None = None,
) -> tuple[dict[str, Any], int]:
    """Validate and atomically store an inbox upload under ``<state_dir>/inbox/<yyyy-mm>/`` mode ``0600``.

    Deduplicates by SHA-256 across all month folders under ``<state_dir>/inbox/``.
    Returns ``(payload, http_status)`` (201 for new file, 200 for duplicate).
    """
    kind = detect_inbox_kind(data, filename=filename)
    digest = hashlib.sha256(data).hexdigest()
    ext = _KIND_EXT[kind]
    state = ignored_folder(state_dir)
    inbox_root = _ensure_private_dir(state / "inbox")
    month = (now or dt.datetime.now(dt.UTC)).strftime("%Y-%m")

    # Dedup across existing month folders.
    for existing in sorted(inbox_root.glob(f"*/{digest}.*")):
        if existing.is_file() and not existing.is_symlink():
            rel = existing.relative_to(state).as_posix()
            return (
                {
                    "ok": True,
                    "duplicate": True,
                    "sha256": digest,
                    "kind": kind,
                    "bytes": len(data),
                    "path": rel,
                },
                200,
            )

    month_dir = _ensure_private_dir(inbox_root / month)
    target = month_dir / f"{digest}.{ext}"
    if target.exists():
        rel = target.relative_to(state).as_posix()
        return (
            {
                "ok": True,
                "duplicate": True,
                "sha256": digest,
                "kind": kind,
                "bytes": len(data),
                "path": rel,
            },
            200,
        )

    fd, tmp_name = tempfile.mkstemp(dir=month_dir, prefix=f".{digest[:12]}-", suffix=".tmp")
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        platform.replace(tmp_name, target)
        with contextlib.suppress(OSError):
            os.chmod(target, 0o600)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise

    rel = target.relative_to(state).as_posix()
    return (
        {
            "ok": True,
            "duplicate": False,
            "sha256": digest,
            "kind": kind,
            "bytes": len(data),
            "path": rel,
        },
        201,
    )


_ALLOWED_SLUGS_ENVIRON_KEY = "bookbot.allowed_slugs"


def _is_query_route(parts: list[str]) -> bool:
    """True if ``parts`` targets Fava's interactive query page, query API, or query download endpoint.

    Note: ``/<book>/extension/FavaDashboards/query`` is intentionally NOT matched here so starter dashboards
    (which execute read-only BQL scoped to the authorized book) continue to work for viewer-only users.
    """
    if len(parts) < 2:
        return False
    page = parts[1].strip().casefold()
    if page in ("query", "download-query"):
        return True
    if page == "api" and len(parts) >= 3 and parts[2].strip().casefold() == "query":
        return True
    return False


def _install_scoped_ledgers(fava_app: Flask) -> None:
    """Restrict Fava's ``LEDGERS`` view per request using ``environ[_ALLOWED_SLUGS_ENVIRON_KEY]``.

    ``ledgers_by_slug`` remains unfiltered so ``BookbotWebApp._slug_map()`` sees all books outside a request
    context, while ``items()``, ``first_slug()``, and ``__getitem__()`` respect the caller's allowed slugs
    inside a Flask request context (preventing unauthorized book names from leaking via ``other_ledgers``).
    """
    from flask import has_request_context, request

    ledgers = fava_app.config["LEDGERS"]
    base = type(ledgers)

    def _allowed() -> frozenset[str] | None:
        if not has_request_context():
            return None
        value = request.environ.get(_ALLOWED_SLUGS_ENVIRON_KEY)
        return value if isinstance(value, frozenset) else None

    class ScopedLedgers(base):  # type: ignore[valid-type,misc]
        def items(self):
            allowed = _allowed()
            all_items = super().items()
            if allowed is None:
                return all_items
            return {slug: ledger for slug, ledger in all_items if slug in allowed}.items()

        def first_slug(self) -> str:
            allowed = _allowed()
            if allowed is None:
                return super().first_slug()
            for slug in self.ledgers_by_slug:
                if slug in allowed:
                    return slug
            raise KeyError("no allowed ledgers")

        def __getitem__(self, slug: str):
            allowed = _allowed()
            if allowed is not None and slug not in allowed:
                raise KeyError(slug)
            return super().__getitem__(slug)

    ledgers.__class__ = ScopedLedgers


# Multi-book WSGI gateway


class BookbotWebApp:
    """Multi-book read-only Fava gateway with optional Cloudflare Access JWT RBAC and inbox upload."""

    def __init__(
        self,
        root: Path | str,
        *,
        mode: str | None = None,
        port: int = 5077,
        bind_host: str | None = None,
        verifier: AccessVerifier | None = None,
        users: UserDirectory | None = None,
        clock: Callable[[], float] = time.monotonic,
        fava_app: Flask | None = None,
    ) -> None:
        self.books = load_books(root)
        if not self.books.books:
            raise ConfigError(f"{self.books.root / 'books.yaml'}: no books defined")
        self.root = self.books.root
        self.hosting = self.books.hosting
        self.mode = mode or self.hosting.mode
        if self.mode not in ("local", "cloudflare-access"):
            raise ConfigError(f"unsupported hosting mode {self.mode!r}")
        self.port = port
        self.bind_host = (bind_host or self.hosting.bind_host or "127.0.0.1").strip()
        if self.mode == "local" and not _is_loopback(self.bind_host):
            raise ConfigError(f"local mode must bind to a loopback host, not {self.bind_host!r}")
        self.clock = clock
        self._key = secrets.token_bytes(32)
        self._sessions: OrderedDict[str, _WebSession] = OrderedDict()
        self._lock = threading.Lock()
        self.state_dir = self.root / self.books.names.lock_dir

        self._main_to_book_id: dict[Path, str] = {
            book.main_path.resolve(): book.id for book in self.books.books.values()
        }

        self.verifier: AccessVerifier | None = None
        self.users: UserDirectory | None = None
        if self.mode == "cloudflare-access":
            self.verifier = verifier or AccessVerifier(self.hosting.access, surface="ui")  # type: ignore[arg-type]
            if users is not None:
                self.users = users
            else:
                if not self.hosting.users_file:
                    raise AccessConfigError("hosting.users_file is required in cloudflare-access mode")
                users_path = Path(self.hosting.users_file)
                if not users_path.is_absolute():
                    users_path = self.root / users_path
                self.users = UserDirectory.from_file(users_path, known_books=self.books.books.keys())

        if fava_app is None:
            from fava.application import create_app

            fava_app = create_app(
                [str(b.main_path) for b in self.books.books.values()],
                read_only=True,
                poll_watcher=True,
            )
        trusted_hosts = [_normalize_host(self.bind_host)]
        if self.mode == "cloudflare-access" and self.hosting.public_ui_origin:
            ui_host = _origin_host(self.hosting.public_ui_origin)
            if ui_host and ui_host not in trusted_hosts:
                trusted_hosts.append(ui_host)
        fava_app.config["TRUSTED_HOSTS"] = trusted_hosts
        _use_public_slugs(fava_app)
        _install_scoped_ledgers(fava_app)
        _escape_texts(fava_app)
        self.fava = fava_app

    def _slug_map(self) -> dict[str, str]:
        """Map current Fava public slug -> book_id."""
        ledgers_by_slug = self.fava.config["LEDGERS"].ledgers_by_slug
        mapping: dict[str, str] = {}
        for slug, ledger in ledgers_by_slug.items():
            resolved = Path(ledger.beancount_file_path).resolve()
            book_id = self._main_to_book_id.get(resolved)
            if book_id is not None:
                mapping[slug] = book_id
        return mapping

    def _allowed_books(self, user: User | None) -> list[str]:
        if user is None:
            return list(self.books.books)
        return [book_id for book_id in self.books.books if user.allows_book(book_id)]

    def _allowed_slugs(self, user: User | None) -> list[tuple[str, str]]:
        return [
            (slug, book_id)
            for slug, book_id in self._slug_map().items()
            if user is None or user.allows_book(book_id)
        ]

    # Sessions (bound to authenticated identity in cloudflare-access mode)

    def _lookup_session(self, request: Request, identity: str) -> _WebSession | None:
        raw = request.cookies.get(SESSION_COOKIE, "")
        if not raw:
            return None
        now = self.clock()
        with self._lock:
            for old in [k for k, s in self._sessions.items() if now - s.used > SESSION_SECONDS]:
                del self._sessions[old]
            sess = self._sessions.get(raw)
            if sess is None:
                return None
            if not hmac.compare_digest(sess.identity.encode("utf-8"), identity.encode("utf-8")):
                return None
            sess.used = now
            self._sessions.move_to_end(raw)
            return sess

    def _new_session(self, identity: str) -> _WebSession:
        raw_id = secrets.token_urlsafe(32)
        csrf = hmac.new(self._key, f"{raw_id}\0{identity}".encode(), hashlib.sha256).hexdigest()
        sess = _WebSession(raw_id, identity, csrf, self.clock())
        with self._lock:
            self._sessions[raw_id] = sess
            while len(self._sessions) > SESSIONS_MAX:
                self._sessions.popitem(last=False)
        return sess

    def _set_session_cookie(self, response: Response, sess: _WebSession) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            sess.id,
            path="/",
            httponly=True,
            secure=True,
            samesite="Lax",
        )

    # WSGI entry point

    def __call__(self, environ: dict[str, Any], start_response: Callable) -> Iterable[bytes]:
        from flask import Request

        request = Request(environ)
        route = "fava"
        is_file = False
        pending_cookie: _WebSession | None = None

        def start(status: str, headers: list[tuple[str, str]], exc_info=None):
            headers = _file_headers(headers) if is_file and status[:1] == "2" else headers
            if route == "fava" and any(
                k.lower() == "content-type" and guard._mimetype(v) == "text/html" for k, v in headers
            ):
                headers = [*headers, ("Content-Security-Policy", FAVA_POLICY)]
            if pending_cookie is not None:
                cookie_val = (
                    f"{SESSION_COOKIE}={pending_cookie.id}; Path=/; HttpOnly; Secure; SameSite=Lax"
                )
                headers = [*headers, ("Set-Cookie", cookie_val)]
            return start_response(status, _safe_headers(headers), exc_info)

        try:
            parts = clean_path(environ.get("SCRIPT_NAME", "") + environ.get("PATH_INFO", ""))
            user: User | None = None
            if self.mode == "cloudflare-access":
                token = request.headers.get(ACCESS_JWT_HEADER, "")
                if not token:
                    return _error("unauthorized", "Missing Cloudflare Access assertion.", 401)(environ, start)
                assert self.verifier is not None and self.users is not None
                try:
                    _claims, user = self.verifier.authenticate(token, self.users)
                except AccessError as e:
                    status = 403 if "not authorized" in str(e) else 401
                    return _error("unauthorized" if status == 401 else "forbidden", str(e), status)(environ, start)
                if request.method in ("GET", "HEAD"):
                    existing = self._lookup_session(request, user.identity)
                    pending_cookie = existing or self._new_session(user.identity)
            else:
                if guard.proxied(request.headers):
                    return _error("not-allowed", "bookbot does not answer through a proxy in local mode.", 403)(
                        environ, start
                    )
                host = request.headers.get("Host") or ""
                if not guard.LOCAL_HOST.fullmatch(host):
                    return _error("not-allowed", "bookbot answers at its local address only.", 403)(environ, start)

            if parts[:1] == [PREFIX]:
                route = "own"
                name = "/".join(parts[1:])
                resp = self._own(request, name, user, pending_cookie)
                if pending_cookie is not None:
                    if resp.headers.get("Set-Cookie") is None:
                        self._set_session_cookie(resp, pending_cookie)
                    pending_cookie = None
                return resp(environ, start)

            if request.method not in ("GET", "HEAD"):
                return _error("not-allowed", "These books are served read-only.", 405)(environ, start)

            if parts[:1] == ["jump"]:
                return _error("not-allowed", "This route is disabled.", 403)(environ, start)

            allowed_slugs = frozenset(s for s, _ in self._allowed_slugs(user)) if user is not None else None
            if parts[:1] == ["static"]:
                inner = self._inner_environ(environ, parts, allowed_slugs=allowed_slugs)
                return self.fava(inner, start)

            if not parts:
                allowed = self._allowed_slugs(user)
                if not allowed:
                    return _error("forbidden", "No books are authorized for this user.", 403)(environ, start)
                return self._redirect([allowed[0][0]])(environ, start)

            slug_map = self._slug_map()
            slug = parts[0]
            book_id = slug_map.get(slug)
            if book_id is None:
                return _error("not-found", "Unknown book.", 404)(environ, start)
            if user is not None and not user.allows_book(book_id):
                return _error("forbidden", "You are not authorized to access this book.", 403)(environ, start)
            if blocked(parts):
                return _error("not-allowed", "This part of Fava is closed.", 403)(environ, start)
            if user is not None and not user.can_query() and _is_query_route(parts):
                return _error("forbidden", "Viewer role is not permitted to run queries.", 403)(environ, start)

            inner = self._inner_environ(environ, parts, allowed_slugs=allowed_slugs)
            is_file = len(parts) >= 2 and parts[1].strip().casefold() in FILE_PAGES
            if is_file:
                inner = {k: v for k, v in inner.items() if not k.startswith("HTTP_IF_")}
            return self.fava(inner, start)
        except Exception:  # noqa: BLE001
            log.error("web gateway error")
            return _error("error", "bookbot could not finish this request.", 500)(environ, start)

    @staticmethod
    def _inner_environ(
        environ: dict[str, Any],
        parts: list[str],
        *,
        allowed_slugs: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        trailing = "/" if environ.get("PATH_INFO", "").endswith("/") and parts else ""
        path = "/" + "/".join(parts) + trailing
        inner = {k: v for k, v in environ.items() if k != _ALLOWED_SLUGS_ENVIRON_KEY}
        inner["SCRIPT_NAME"] = ""
        inner["PATH_INFO"] = path.encode("utf-8").decode("latin-1")
        if allowed_slugs is not None:
            inner[_ALLOWED_SLUGS_ENVIRON_KEY] = allowed_slugs
        return inner

    @staticmethod
    def _redirect(parts: list[str]) -> Response:
        from flask import Response

        path = "/" + "/".join(quote(p, safe=":@") for p in parts) + "/"
        resp = Response(status=302)
        resp.autocorrect_location_header = False
        resp.headers["Location"] = path
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def _own(
        self,
        request: Request,
        name: str,
        user: User | None,
        session: _WebSession | None,
    ) -> Response:
        if name == "health":
            if request.method != "GET":
                return _error("not-allowed", "Method not allowed.", 405)
            return _json_response({
                "ok": True,
                "app": "bookbot",
                "version": __version__,
                "mode": self.mode,
                "books": self._allowed_books(user),
            })

        if name == "session":
            if request.method != "GET":
                return _error("not-allowed", "Method not allowed.", 405)
            if self.mode != "cloudflare-access" or user is None:
                return _json_response({"ok": True, "mode": self.mode, "books": self._allowed_books(user)})
            sess = session or self._new_session(user.identity)
            resp = _json_response({
                "ok": True,
                "mode": self.mode,
                "email": user.email,
                "identity": user.identity,
                "roles": sorted(user.roles),
                "books": self._allowed_books(user),
                "csrf": sess.csrf,
            })
            self._set_session_cookie(resp, sess)
            return resp

        if name == "inbox/upload":
            if self.mode != "cloudflare-access" or user is None:
                return _error("not-allowed", "Inbox upload is enabled in cloudflare-access mode only.", 403)
            if request.method != "POST":
                return _error("not-allowed", "Method not allowed.", 405)
            if not user.can_upload_inbox():
                return _error("forbidden", "Only bookkeeper or owner roles may upload to the inbox.", 403)
            return self._handle_inbox_upload(request, user)

        return _error("not-found", "There is no such endpoint.", 404)

    def _handle_inbox_upload(self, request: Request, user: User) -> Response:
        site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site == "cross-site":
            return _error("forbidden", "Cross-site upload refused.", 403)
        if self.hosting.public_ui_origin:
            origin = (request.headers.get("Origin") or "").strip().rstrip("/")
            expected = self.hosting.public_ui_origin.strip().rstrip("/")
            if origin and origin != expected:
                return _error("forbidden", "Origin mismatch.", 403)
        sess = self._lookup_session(request, user.identity)
        if sess is None:
            return _error("forbidden", "Valid session cookie bound to authenticated user is required.", 403)
        given_csrf = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(given_csrf.encode("utf-8", "replace"), sess.csrf.encode("ascii")):
            return _error("forbidden", "Missing or invalid CSRF token.", 403)

        ctype = guard._mimetype(request.headers.get("Content-Type"))
        if ctype == "multipart/form-data":
            if request.content_length is not None and request.content_length > INBOX_UPLOAD_MAX + 64 * 1024:
                return _error("too-large", f"Uploaded file exceeds the {INBOX_UPLOAD_MAX // (1024 * 1024)} MB limit.",
                              413)
            uploaded = request.files.get("file")
            if uploaded is None:
                return _error("bad-request", "Multipart upload must include a 'file' field.", 400)
            filename = uploaded.filename or ""
            raw = uploaded.stream.read(INBOX_UPLOAD_MAX + 1)
        else:
            length_raw = request.headers.get("Content-Length", "")
            if length_raw:
                if not (length_raw.isascii() and length_raw.isdigit()):
                    return _error("bad-request", "Invalid Content-Length header.", 400)
                length = int(length_raw)
                if length > INBOX_UPLOAD_MAX:
                    return _error(
                        "too-large",
                        f"Uploaded file exceeds the {INBOX_UPLOAD_MAX // (1024 * 1024)} MB limit.",
                        413,
                    )
                raw = request.environ["wsgi.input"].read(length)
            else:
                raw = request.environ["wsgi.input"].read(INBOX_UPLOAD_MAX + 1)
            query = dict(parse_qsl(request.environ.get("QUERY_STRING", ""), keep_blank_values=True))
            filename = request.headers.get("X-Bookbot-Filename") or query.get("filename") or ""

        if len(raw) > INBOX_UPLOAD_MAX:
            return _error("too-large", f"Uploaded file exceeds the {INBOX_UPLOAD_MAX // (1024 * 1024)} MB limit.", 413)
        try:
            payload, status = store_inbox_upload(self.state_dir, raw, filename=filename)
        except UploadError as e:
            return _error("invalid-upload", str(e), e.status)
        return _json_response(payload, status)


def make_server(app: BookbotWebApp):
    """Create a threaded WSGI server bound to ``(app.bind_host, app.port)``."""
    from socketserver import TCPServer, ThreadingMixIn
    from wsgiref.simple_server import WSGIServer

    class WebGatewayServer(ThreadingMixIn, WSGIServer):
        daemon_threads = True
        allow_reuse_address = sys.platform != "win32"
        allow_reuse_port = False
        request_queue_size = 64

        def server_bind(self) -> None:
            TCPServer.server_bind(self)
            self.server_name = app.bind_host
            self.server_port = self.server_address[1]
            self.setup_environ()

    server = WebGatewayServer((app.bind_host, app.port), _Request)
    server.set_app(app)
    return server


def serve_main(argv: list[str] | None = None) -> int:
    """`bookbot serve` CLI entry point."""
    ap = argparse.ArgumentParser(
        prog="bookbot serve",
        allow_abbrev=False,
        description="Serve the multi-book read-only web gateway (and inbox upload in cloudflare-access mode).",
    )
    ap.add_argument("--root", default=None, help="Repo root containing books.yaml.")
    ap.add_argument("--host", default=None, help="Bind host (defaults to books.yaml hosting.bind_host).")
    ap.add_argument("--port", type=int, default=5077, help="Port to listen on (default: %(default)s).")
    ap.add_argument("--mode", choices=("local", "cloudflare-access"), default=None,
                    help="Hosting mode (defaults to books.yaml hosting.mode).")
    args = ap.parse_args(argv)
    try:
        root = Path(args.root).expanduser().resolve() if args.root else find_root()
        app = BookbotWebApp(root, mode=args.mode, port=args.port, bind_host=args.host)
        server = make_server(app)
    except (ConfigError, AccessConfigError, FileNotFoundError, PermissionError, OSError) as e:
        print(f"bookbot serve: {e}", file=sys.stderr)
        return 2
    print(f"bookbot serve: listening on http://{app.bind_host}:{app.port}/ ({app.mode})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
