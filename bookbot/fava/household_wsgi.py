"""The household server: one WSGI app in one process, on 127.0.0.1, with Fava behind a wall and bookbot's own routes at
`/_bookbot/`. `bookbot fava --household` and `bookbot fava --read-only` serve it (bookbot.launch).

  the wall       Fava gets GET requests only, and none for its editor, its import page, its source files or its
                 importers (blocked). The app of Fava is made with read_only=True in both modes: a second wall behind
                 the first.
  /_bookbot/     GET: health, session, entry, waiting, categories, store-history, prefs, history, banks, connections,
                 doctor, update, help, jobs/<id> (jobs/current: the newest one of the session).
                 POST, household mode only: preview, commit, upload, simplefin/claim, simplefin/accounts,
                 jobs/refresh, jobs/version, jobs/update.
  / and /<book>/ the first page of the preferences. The address of a book is its title in Fava, so it can change: an
                 address with an older title leads to the same page of the book as it is called now.

Who may ask (bookbot.fava.guard.household): the exact Host, no proxy, no other site. A POST also needs the exact Origin,
Sec-Fetch-Site: same-origin, the session cookie `bookbot_<port>` (HttpOnly, SameSite=Strict) and its CSRF value in the
header X-Bookbot-CSRF. A session is a value in the memory of this process: it ends with the server.

Read-only mode has no session, no job and no POST at all. It writes nothing, and it has no log file.

A document of the books that can hold a script (HTML, SVG) is a download with no rights (_file_headers): on the page of
bookbot, that script could press Save.

A text of a bank is text on the pages of Fava too. The journal of Fava writes the names and notes of the entries as they
are, so a store whose name is HTML would be a part of the page. Here its templates escape each text (_escape_texts), and
a page of Fava runs no script that is written in it (FAVA_POLICY).

The path that is checked is the path that Fava gets: decoded until nothing changes, with no empty part and no dot
segment (clean_path). So no spelling of an address passes the wall as one thing and reaches Fava as another.

The HTTP server is the one of the standard library with one thread for each connection (HouseholdServer). A body has a
length of at most 1 MB (20 MB for an upload), and it is read only after every other check.

Every answer says that no page may show it in a frame, and none has a CORS header. An error is JSON: a code and a plain
sentence (household_actions.CODES). The log has the time, the method, the route and the status, never an address, a
query, a body or the text of an exception.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import json
import logging
import logging.handlers
import os
import re
import secrets
import socket
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from pathlib import Path
from socketserver import TCPServer, ThreadingMixIn
from typing import IO, TYPE_CHECKING, Any, cast
from urllib.parse import parse_qsl, quote, unquote
from wsgiref.simple_server import ServerHandler, WSGIRequestHandler, WSGIServer

from bookbot import __version__
from bookbot.dashboards import custom
from bookbot.fava import guard, household_help
from bookbot.fava.household_actions import PAGE, PAGE_MAX, UPLOAD_MAX, Household, Refusal, Session, refuse
from bookbot.launch import RESERVED_SLUGS

if TYPE_CHECKING:  # Flask comes with the fava extra, so a function that makes one of these imports it.
    from flask import Flask, Request, Response

HOST = "127.0.0.1"
MODES = ("household", "read-only")
PREFIX = "_bookbot"
CSRF_HEADER = "X-Bookbot-CSRF"
JSON_MAX = 1024 * 1024
QUERY_MAX = 8 * 1024
FIELDS_MAX = 20  # The fields of one query.
SESSIONS_MAX = 64
SESSION_SECONDS = 12 * 3600  # Since its last request.
GET_ROUTES = ("health", "session", "bootstrap", "entry", "waiting", "categories", "store-history", "prefs", "history",
              "banks", "connections", "doctor", "update", "help")
SLUG_POLL_SECONDS = 0.5
POST_ROUTES = ("preview", "commit", "upload", "simplefin/claim", "simplefin/accounts", "jobs/refresh", "jobs/version",
               "jobs/update")
FAVA_ROOTS = RESERVED_SLUGS - {PREFIX}  # The first part of an address of Fava that is no book.
DATES = ["extension", "FavaDashboards", "v2_ledger"]  # Of a book: /<book>/extension/FavaDashboards/v2_ledger.
NO_TRANSACTIONS = "no transactions found"  # What fava-dashboards says of a book with none.
FILE_PAGES = ("document", "statement")  # The pages of Fava that give a file of the books as it is.
# The files that a browser only shows. Any other type (HTML, SVG, XML) can hold a script.
PASSIVE = frozenset({"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "text/plain",
                     "text/csv"})
# The policy of each page of Fava, besides the one of the wall: scripts of this server only, and none that is written in
# the page or in an attribute (onerror). fava-dashboards compiles the pages in the browser, so it needs eval.
FAVA_POLICY = "script-src 'self' 'unsafe-eval'; object-src 'none'; base-uri 'self'; form-action 'self'"
NO_ESCAPE = re.compile(r"(\{%[-+]?\s*autoescape\s+)false(\s*[-+]?%\})", re.I)
IDLE_SECONDS = 30.0  # A connection with nothing for this long ends.
LINE_MAX = 65536  # The bytes of the first line of a request.
LINGER_SECONDS, LINGER_BYTES = 2.0, JSON_MAX  # See HouseholdServer.shutdown_request.
LOG_NAME = "household.log"  # In the state folder (.ingest/), in household mode with no terminal.
LOG_BYTES = 1_000_000  # Then a new file. One older copy stays.
BAD_REQUEST = "The page sent something that bookbot does not accept, so nothing was changed."
log = logging.getLogger("bookbot.household")


# Addresses


def clean_path(raw: str) -> list[str]:
    """The parts of a WSGI path: decoded until nothing changes, with "\\" as "/", with no empty part, and with the dot
    segments done. A path that never comes to rest is refused."""
    text = raw.encode("latin-1", "replace").decode("utf-8", "replace")
    for _ in range(8):
        again = unquote(text, errors="replace")
        if again == text:
            break
        text = again
    else:
        refuse("not-allowed")
    parts: list[str] = []
    for part in text.replace("\\", "/").split("/"):
        if part == "..":
            del parts[-1:]
        elif part not in ("", "."):
            parts.append(part)
    return parts


def blocked(parts: list[str]) -> bool:
    """The addresses of Fava that no GET may reach, for any book: its editor, its import page, the text of the source
    files, and the importers."""
    page, *rest = [p.strip().casefold() for p in parts[1:3]] or [""]
    if page in ("editor", "import"):
        return True
    # api/imports only lists the files of the import folders, but for that it runs each importer of the books.
    return page == "api" and bool(rest) and rest[0].startswith(("source", "extract", "imports"))


def folder_id(root: Path | str, book: str = "") -> str:
    """An id of a books folder (and of a book in it) that says nothing about its name."""
    text = f"bookbot folder\0{Path(root).resolve()}\0{book}"
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:24]


# Answers


def _json(data: dict, status: int = 200) -> Response:
    from flask import Response

    return Response(json.dumps(data, ensure_ascii=True), status, content_type="application/json; charset=utf-8")


def _error(e: Refusal) -> Response:
    return _json({"ok": False, "code": e.code, "error": e.sentence, **e.extra}, e.status)


def _safe_headers(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The headers of an answer with the rules of the wall: no frame, no CORS, no guess of the type. A policy that the
    answer has stays as it is. The one of the wall comes besides it: a browser obeys each policy of an answer."""
    kept = [(k, v) for k, v in headers if not k.lower().startswith("access-control-") and k.lower() not in (
        "x-frame-options", "x-content-type-options", "referrer-policy")]
    return [*kept, ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "same-origin"), ("Content-Security-Policy", "frame-ancestors 'none'")]


def _file_headers(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The headers of a file of the books. A file that can hold a script is a download, and a browser that shows it all
    the same gives it an origin of its own (sandbox). So its script cannot ask bookbot for anything. Each type that the
    answer names must be a passive one: which of two a browser takes is not known."""
    kinds = [v for k, v in headers if k.lower() == "content-type"]
    if kinds and all(guard._mimetype(kind) in PASSIVE for kind in kinds):
        return headers
    name = next((v.partition(";")[2] for k, v in headers if k.lower() == "content-disposition"), "")
    return [*((k, v) for k, v in headers if k.lower() != "content-disposition"),
            ("Content-Disposition", "attachment" + (f";{name}" if name else "")),
            ("Content-Security-Policy", "sandbox")]


class HouseholdApp:
    """The WSGI app. fava: the WSGI app of Fava, made with read_only=True. slug: the address of the book in Fava now."""

    def __init__(self, house: Household, fava: Callable, port: int, mode: str, slug: Callable[[], str],
                 clock: Callable[[], float] = time.monotonic) -> None:
        if mode not in MODES:
            raise ValueError(f"mode is one of {', '.join(MODES)}")
        self.house, self.fava, self.port, self.mode, self.slug, self.clock = house, fava, port, mode, slug, clock
        self._key = secrets.token_bytes(32)
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def read_only(self) -> bool:
        return self.mode == "read-only"

    @property
    def cookie(self) -> str:
        return f"bookbot_{self.port}"

    def __call__(self, environ: dict, start_response: Callable) -> Iterable[bytes]:
        from flask import Request

        route, is_file = "?", False

        def start(status: str, headers: list[tuple[str, str]], exc_info=None):
            log.info("%s %s %s", method, route, status[:3])
            headers = _file_headers(headers) if is_file and status[:1] == "2" else headers
            if route == "fava" and any(k.lower() == "content-type" and guard._mimetype(v) == "text/html"
                                       for k, v in headers):
                headers = [*headers, ("Content-Security-Policy", FAVA_POLICY)]
            return start_response(status, _safe_headers(headers), exc_info)

        method = environ.get("REQUEST_METHOD", "")
        method = method if method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS") else "OTHER"
        request = Request(environ)
        try:
            parts = clean_path(environ.get("SCRIPT_NAME", "") + environ.get("PATH_INFO", ""))
            if parts[:1] == [PREFIX]:
                name = "/".join(parts[1:])
                route = name if name in (*GET_ROUTES, *POST_ROUTES) else "jobs" if parts[1:2] == ["jobs"] else "unknown"
                answer = self._own(request, name)
                answer.headers["Cache-Control"] = "no-store"
            else:
                route = "fava"
                own = self._wall(request, parts)
                if own is None:
                    path = "/" + "/".join(parts) + ("/" if environ.get("PATH_INFO", "").endswith("/") and parts else "")
                    inner = {**environ, "SCRIPT_NAME": "", "PATH_INFO": path.encode("utf-8").decode("latin-1")}
                    is_file = any(p.strip().casefold() in FILE_PAGES for p in parts[1:2])
                    if parts[1:] == DATES:
                        return self._dates(inner, start)
                    if is_file:  # Always the whole answer: a 304 has no type, and it would change the kept headers.
                        inner = {k: v for k, v in inner.items() if not k.startswith("HTTP_IF_")}
                    return self.fava(inner, start)
                answer = own
        except Refusal as e:
            answer = _error(e)
            answer.headers["Cache-Control"] = "no-store"
        except Exception as e:  # noqa: BLE001  No text of an exception comes out, and none goes into the log.
            log.error("%s %s failed: %s", method, route, type(e).__name__)
            answer = _error(Refusal("not-allowed", "bookbot could not finish this. Load the page again to see what the "
                                    "books hold now.", 500))
            answer.headers["Cache-Control"] = "no-store"
        return answer(environ, start)

    def _dates(self, environ: dict, start_response: Callable) -> Iterable[bytes]:
        """The dates of the book, that fava-dashboards asks Fava for on each page. For a book with no transaction the
        answer is an error of the server (500), and the browser of a new household would write one in its console for
        each page. It is no error: the answer stays as it is, with the status 200, and the page reads it (data.tsx)."""
        from flask import Response

        answer = Response.from_app(self.fava, environ, buffered=True)
        if answer.status_code == 500:
            with contextlib.suppress(ValueError, AttributeError):
                if json.loads(answer.get_data()).get("error") == NO_TRANSACTIONS:
                    answer.status_code = 200
        return answer(environ, start_response)

    # The wall in front of Fava

    def _wall(self, request: Request, parts: list[str]) -> Response | None:
        """The answer of bookbot to an address of Fava, or None: Fava answers."""
        if request.method != "GET" or blocked(parts):
            refuse("not-allowed", "These books are changed through bookbot only, so this part of Fava is closed.")
        if guard.proxied(request.headers):
            refuse("not-allowed", "bookbot does not answer through a proxy.")
        here = guard.local_address(self.port)
        host = request.headers.get("Host")
        query = environ_query(request)
        slash = request.environ.get("PATH_INFO", "").endswith("/")
        if host == f"localhost:{self.port}":  # Another origin for a browser. The pages work at one address only.
            return self._go(parts, query, slash, base=f"http://{here}")
        if host != here:
            refuse("not-allowed", "bookbot answers at its own address only.")
        if not parts:
            return self._home()
        if parts[0] in FAVA_ROOTS or "." in parts[0]:  # No address of a book has a point in it.
            return None
        if len(parts) == 1:
            return self._home()
        slug = self.slug()
        return None if parts[0] == slug else self._go([slug, *parts[1:]], query, slash)

    @staticmethod
    def _go(parts: list[str], query: str, slash: bool = True, base: str = "") -> Response:
        """A redirect to an address on this server. Each part is quoted, so it cannot name another place."""
        from flask import Response

        path = "/" + "/".join(quote(p, safe=":@") for p in parts) + ("/" if slash and parts else "")
        answer = Response(status=302)
        answer.autocorrect_location_header = False
        answer.headers["Location"] = base + path + (f"?{query}" if query else "")
        answer.headers["Cache-Control"] = "no-store"
        return answer

    def _home(self) -> Response:
        """The first page of the preferences, at the address that the book has at this moment. A book that cannot be
        read leads to the recovery page."""
        house = self.house
        try:
            slug = self.slug()
            path, on = custom.dashboards_file(house.ledger())
            name = house.prefs()["home"]["name"]
        except Exception as e:  # noqa: BLE001  The person must land on a page that opens.
            log.error("the first page failed: %s", type(e).__name__)
            return self._go([PREFIX, "help"], "", False)
        if not on or not path.is_file():
            return self._go([slug, "income_statement"], "")
        return self._go([slug, "extension", "FavaDashboards"], f"dashboard={custom.fava_slug(name)}")

    # /_bookbot/

    def _own(self, request: Request, name: str) -> Response:
        """A route of bookbot."""
        post = request.method == "POST"
        if self.read_only and request.method != "GET":
            answer = _error(Refusal("not-allowed", "These books are open for reading only.", 405))
            answer.headers["Allow"] = "GET"
            return answer
        job = name.removeprefix("jobs/") if name.startswith("jobs/") else ""
        known_get = name in GET_ROUTES or (bool(job) and "/" not in job and name not in POST_ROUTES)
        known_post = name in POST_ROUTES and not self.read_only
        if not known_get and not known_post:
            refuse("not-allowed", "There is no such page.", 404)
        if (request.method, True) not in (("GET", known_get), ("POST", known_post)):
            answer = _error(Refusal("not-allowed", "This page does not take that kind of request.", 405))
            answer.headers["Allow"] = "GET" if known_get else "POST"
            return answer
        from bookbot.config import is_hosted

        if is_hosted() and name in ("update", "jobs/version", "jobs/update"):
            refuse("not-allowed", "Updates are disabled in hosted mode.", 403)
        if guard.household(request.headers, self.port, post):
            refuse("not-allowed", "bookbot answers its own pages on this computer only.")
        return self._post(request, name, self._session(request)) if post else self._get(request, name, job)

    def _known(self, request: Request) -> Session | None:
        """The session of the cookie, when this server made it and it is not too old."""
        value = request.cookies.get(self.cookie, "")
        now = self.clock()
        with self._lock:
            for old in [k for k, s in self._sessions.items() if now - s.used > SESSION_SECONDS]:
                del self._sessions[old]
            found = self._sessions.get(value)
            if found is not None:
                found.used = now
                self._sessions.move_to_end(value)
            return found

    def _session(self, request: Request) -> Session:
        """The session of a POST: its cookie, and its CSRF value in the header (compared in constant time)."""
        session = self._known(request)
        if session is None:
            refuse("session-ended")
        given = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(given.encode("utf-8", "replace"), session.csrf.encode("ascii")):
            refuse("not-allowed", "The page did not prove that it is a page of bookbot. Load it again.")
        return session

    def _new_session(self) -> Session:
        value = secrets.token_urlsafe(32)
        csrf = hmac.new(self._key, value.encode("ascii"), hashlib.sha256).hexdigest()
        session = Session(value, csrf, self.clock())
        with self._lock:
            self._sessions[value] = session
            while len(self._sessions) > SESSIONS_MAX:
                self._sessions.popitem(last=False)
        return session

    def _args(self, request: Request) -> dict[str, str]:
        query = environ_query(request)
        if len(query) > QUERY_MAX:
            refuse("not-allowed", "The request is too long.", 400)
        try:
            pairs = parse_qsl(query, keep_blank_values=True, max_num_fields=FIELDS_MAX)
        except ValueError:
            pairs = None
        if pairs is None:
            refuse("not-allowed", "The request names too many things.", 400)
        if len({k for k, _ in pairs}) != len(pairs):
            refuse("not-allowed", "The request names one thing two times.", 400)
        return dict(pairs)

    def _get(self, request: Request, name: str, job: str) -> Response:
        house = self.house
        if job:
            return _json(house.job(None if self.read_only else self._known(request), job))
        if name == "health":
            return _json({"ok": True, "app": "bookbot", "version": __version__, "mode": self.mode,
                          "folder": folder_id(house.root), "book": folder_id(house.root, house.book.id)})
        if name == "session":
            return self._session_answer(request)
        if name == "help":
            return self._help()
        args = self._args(request)
        if name == "bootstrap":
            if args:
                refuse("not-allowed", "This page takes no more words in its address.", 400)
            return self._bootstrap_answer(request)
        if name == "entry":
            return _json(house.entry(args))
        if name == "store-history":
            return _json(house.store_history(args))
        if name == "waiting":
            offset = args.pop("offset", "0")
            limit = args.pop("limit", str(PAGE))
            if (args or not (offset.isascii() and offset.isdigit()) or len(offset) > 9
                    or not (limit.isascii() and limit.isdigit()) or len(limit) > 9
                    or not 1 <= int(limit) <= PAGE_MAX):
                refuse("not-allowed", f"offset is a whole number, and limit is from 1 to {PAGE_MAX}.", 400)
            return _json(house.waiting(int(offset), int(limit)))
        if args:
            refuse("not-allowed", "This page takes no more words in its address.", 400)
        views = {"categories": house.categories, "prefs": house.prefs, "history": house.history, "banks": house.banks,
                 "connections": house.connections, "doctor": house.doctor, "update": house.version}
        return _json(views[name]())

    def _session_answer(self, request: Request) -> Response:
        if self.read_only:
            return _json({"mode": self.mode})
        if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            refuse("not-allowed")  # A page of another port of this computer is same-site, and no page of bookbot.
        session = self._known(request) or self._new_session()
        answer = _json({"ok": True, "mode": self.mode, "csrf": session.csrf})
        answer.set_cookie(self.cookie, session.id, path=f"/{PREFIX}/", httponly=True, samesite="Strict")
        return answer

    def _bootstrap_answer(self, request: Request) -> Response:
        house = self.house
        session: Session | None = None
        if self.read_only:
            sess: dict[str, Any] = {"mode": self.mode}
        else:
            if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                refuse("not-allowed")
            session = self._known(request) or self._new_session()
            sess = {"ok": True, "mode": self.mode, "csrf": session.csrf}

        def safe(fn: Callable[[], dict]) -> dict:
            try:
                return fn()
            except Refusal as e:
                return {"ok": False, "code": e.code, "error": e.sentence, **e.extra}

        answer = _json({
            "ok": True,
            "session": sess,
            "prefs": safe(house.prefs),
            "categories": safe(house.categories),
            "banks": safe(house.banks),
            "history": safe(house.history),
        })
        if session is not None:
            answer.set_cookie(self.cookie, session.id, path=f"/{PREFIX}/", httponly=True, samesite="Strict")
        return answer

    def _help(self) -> Response:
        from flask import Response

        nonce = secrets.token_urlsafe(18)
        try:
            text = household_help.page(household_help.gather(self.house, self.read_only, self.slug), nonce)
        except Exception as e:  # noqa: BLE001  This page opens always.
            log.error("the help page failed: %s", type(e).__name__)
            text = household_help.fallback()
        answer = Response(text, content_type="text/html; charset=utf-8")
        answer.headers["Content-Security-Policy"] = household_help.policy(nonce)
        return answer

    def _length(self, request: Request, most: int) -> int:
        text = request.headers.get("Content-Length", "")
        if request.headers.get("Transfer-Encoding") or not (text.isascii() and text.isdigit()):
            refuse("not-allowed", "The request does not say how long it is.", 400)
        digits = text.lstrip("0") or "0"
        if len(digits) > len(str(most)) or int(digits) > most:  # int() refuses a number of thousands of digits.
            refuse("not-allowed", "The request is too big.", 413)
        return int(digits)

    def _body(self, request: Request, allowed: set[str], needed: set[str]) -> dict[str, Any]:
        """The JSON object of a POST, with the allowed keys only."""
        if guard._mimetype(request.headers.get("Content-Type")) != guard.JSON_TYPE:
            refuse("not-allowed", "The page must send JSON.", 415)
        length = self._length(request, JSON_MAX)
        try:
            data = json.loads(request.environ["wsgi.input"].read(length).decode("utf-8"))
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict) or not needed <= set(data) <= allowed:
            refuse("not-allowed", BAD_REQUEST, 400)
        return data

    def _post(self, request: Request, name: str, session: Session) -> Response:
        house = self.house
        if name == "upload":
            if guard._mimetype(request.headers.get("Content-Type")) != "application/octet-stream":
                refuse("not-allowed", "The page must send the file as it is.", 415)
            args = self._args(request)
            if set(args) != {"type"}:
                refuse("not-allowed", "Say the type of the file, and nothing else.", 400)
            length = self._length(request, UPLOAD_MAX)
            return _json(house.upload(session, args["type"].lower(), request.environ["wsgi.input"], length))
        if self._args(request):
            refuse("not-allowed", "This page takes no words in its address.", 400)
        if name == "preview":
            body = self._body(request, {"action", "input"}, {"action"})
            given = body.get("input", {})
            if not isinstance(given, dict) or not isinstance(body["action"], str):
                refuse("not-allowed", BAD_REQUEST, 400)
            return _json(house.preview(session, body["action"], given))
        texts: tuple[set[str], set[str]] = {
            "commit": ({"preview_id"}, {"preview_id"}), "simplefin/claim": ({"token", "step"}, {"token"}),
            "simplefin/accounts": ({"step", "again"}, set()), "jobs/version": (set(), set()),
            "jobs/refresh": ({"step", "preview_id", "upload_id"}, {"step"}),
            "jobs/update": ({"version"}, {"version"})}[name]
        body = self._body(request, *texts)
        if not all(isinstance(v, str) for v in body.values()):
            refuse("not-allowed", BAD_REQUEST, 400)
        if name == "commit":
            return _json(house.commit(session, body["preview_id"]))
        if name == "simplefin/claim":
            return _json(house.claim(body["token"], body.get("step", "")))
        if name == "simplefin/accounts":
            return _json(house.accounts(session, body.get("step", ""), body.get("again", "") == "yes"), 202)
        if name == "jobs/refresh":
            more = (body.get("preview_id", ""), body.get("upload_id", ""))
            return _json(house.refresh(session, body["step"], *more), 202)
        if name == "jobs/version":
            return _json(house.look_for_version(session), 202)
        return _json(house.update(body["version"]))


def environ_query(request: Request) -> str:
    """The query of a request, as ASCII: what is not is quoted."""
    return quote(request.environ.get("QUERY_STRING", "").encode("latin-1", "replace"), safe="%/?:@!$&'()*+,;=-._~#[]")


def public_slug(slug: str) -> str:
    """The address of a book on this server: the one that Fava makes from its title, but never an address that Fava or
    bookbot uses itself. A book with the title "Static" is at /book-static/."""
    return f"book-{slug}" if slug in RESERVED_SLUGS else slug


def _use_public_slugs(fava: Flask) -> None:
    """Make Fava know its book by public_slug, so that its routes and each link in its pages have that address."""
    ledgers = fava.config["LEDGERS"]
    base = type(ledgers)

    class Public(base):  # type: ignore[valid-type,misc]  # The class that this Fava has.
        @property
        def ledgers_by_slug(self):
            return {public_slug(slug): ledger for slug, ledger in super().ledgers_by_slug.items()}

        def first_slug(self) -> str:
            return next(iter(self.ledgers_by_slug))

    ledgers.__class__ = Public


def _escape_texts(fava: Flask) -> None:
    """Make each template of Fava escape the texts that it writes. The one of the journal turns that off, for speed, and
    a name that comes from a bank would then be a part of the page."""
    loader: Any = fava.jinja_env.loader
    read = loader.get_source

    def get_source(environment, template):
        source, name, fresh = read(environment, template)
        return NO_ESCAPE.sub(r"\1true\2", source), name, fresh

    loader.get_source = get_source


def make_app(root: Path | str, book: str, port: int, mode: str) -> HouseholdApp:
    """The app of a book: Fava, made read-only in both modes, behind the wall."""
    from fava.application import create_app

    house = Household(root, book)
    # poll_watcher: Fava looks at the times of the files at each page. So a change shows at once, and there is no thread
    # and no watcher of the system.
    fava = create_app([str(house.book.main_path)], read_only=True, poll_watcher=True)
    fava.config["TRUSTED_HOSTS"] = [HOST]
    _use_public_slugs(fava)
    _escape_texts(fava)
    loading, seen = threading.Lock(), [0]
    checked: list[float] = [0.0]
    cached: list[str] = [""]
    main_stat: list[tuple[int, int, int] | None] = [None]

    def _main_stat() -> tuple[int, int, int] | None:
        try:
            st = house.book.main_path.stat()
            return (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return None

    def slug() -> str:
        """The address of the book at this moment: Fava makes it from the title. It loads the book again when a file
        changed, as each page of Fava does, and after a write of this server (that can be a new file). External
        polling of ledger.changed() is cached for SLUG_POLL_SECONDS when no write occurred and main_path is intact."""
        with loading:
            ledger = fava.config["LEDGERS"].ledgers[0]
            now = time.monotonic()
            if seen[0] != house.writes:
                seen[0] = house.writes
                ledger.load_file()
                checked[0] = now
                main_stat[0] = _main_stat()
                cached[0] = next(iter(fava.config["LEDGERS"].ledgers_by_slug))
            else:
                cur_stat = _main_stat()
                if not cached[0] or cur_stat != main_stat[0] or now - checked[0] >= SLUG_POLL_SECONDS:
                    ledger.changed()
                    checked[0] = now
                    main_stat[0] = cur_stat
                    cached[0] = next(iter(fava.config["LEDGERS"].ledgers_by_slug))
            return cached[0]

    return HouseholdApp(house, fava, port, mode, slug)


# The log


class _SafeFormatter(logging.Formatter):
    """A record as the time, the level, the name of the logger, and (for bookbot's own records only) its text. The text
    of another logger, and each traceback, can hold a path or bank text: only the type of the error is said."""

    def format(self, record: logging.LogRecord) -> str:
        when = self.formatTime(record, "%Y-%m-%d %H:%M:%S")
        said = record.getMessage() if record.name == log.name else "a message"
        kind = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else ""
        return f"{when} {record.levelname} {record.name}: {said}" + (f" ({kind})" if kind else "")


class _PrivateLog(logging.handlers.RotatingFileHandler):
    """A log file that only its owner can read, with one older copy."""

    def _open(self):
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0),
                     0o600)
        return open(fd, "a", encoding="utf-8", newline="\n")


def set_up_log(folder: Path | None) -> None:
    """Send every record of this process through the safe formatter: to a file in folder, or (None) to stderr. The
    loggers of Fava write tracebacks and addresses, so their own handlers go."""
    handler: logging.Handler
    if folder is not None:
        from bookbot.generated import ignored_folder

        handler = _PrivateLog(ignored_folder(folder) / LOG_NAME, maxBytes=LOG_BYTES, backupCount=1, encoding="utf-8")
    else:
        handler = logging.StreamHandler()
        handler.setLevel(logging.WARNING)
    handler.setFormatter(_SafeFormatter())
    for old in list(logging.root.handlers):
        logging.root.removeHandler(old)
    logging.root.addHandler(handler)
    logging.root.setLevel(logging.WARNING)
    log.setLevel(logging.INFO)


def give_streams() -> bool:
    """Under pythonw there is no standard output and no standard error. Give the process silent ones, so that a library
    that writes to them does not stop it. True when one was missing."""
    missing = sys.stdout is None or sys.stderr is None
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8", newline="\n"))  # Open until the process ends.
    return missing


# The server


class _Nothing(io.TextIOBase):
    """A text stream that keeps nothing: what a library writes to `wsgi.errors` can hold an address or bank text."""

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        return len(text)


class _Answer(ServerHandler):
    """One answer of the server. The variables of this process are no headers of a request, and a crash of the app
    writes no traceback."""

    os_environ: dict[str, str] = {}
    server_software = "bookbot"
    error_headers = [*_safe_headers([]), ("Content-Type", "text/plain"), ("Cache-Control", "no-store")]

    def log_exception(self, exc_info) -> None:
        log.error("an answer failed: %s", exc_info[0].__name__ if exc_info[0] else "?")


class _Request(WSGIRequestHandler):
    """One connection, with one request."""

    timeout = IDLE_SECONDS  # For each wait on the socket: a client that sends nothing does not keep a thread.

    def setup(self) -> None:
        self.request.settimeout(self.timeout)
        super().setup()

    def get_environ(self) -> dict:
        for name in [k for k in self.headers.keys() if "_" in k]:  # WSGI cannot tell X_Real_IP from X-Real-IP.
            del self.headers[name]
        return super().get_environ()

    def handle(self) -> None:
        self.raw_requestline = self.rfile.readline(LINE_MAX + 1)
        if len(self.raw_requestline) > LINE_MAX:
            self.requestline = self.request_version = self.command = ""
            self.send_error(414)
            return
        if not self.raw_requestline or not self.parse_request():  # parse_request sent the error itself.
            return
        # An answer to HTTP/0.9 has no headers, so the app gets no such request. An address with a host is for a proxy.
        if self.request_version == "HTTP/0.9" or not self.path.startswith("/"):
            self.send_error(400)
            return
        answer = _Answer(self.rfile, cast("IO[bytes]", self.wfile), _Nothing(), self.get_environ(), multithread=True)
        answer.request_handler = self  # type: ignore[attr-defined]  # wsgiref reads it, and declares it nowhere.
        answer.run(self.server.get_app())  # type: ignore[attr-defined]  # The server is a WSGIServer.

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """An answer to a request that is not HTTP as it should be. It repeats nothing of the request."""
        log.info("a bad request: %s", int(code))
        body = json.dumps({"ok": False, "code": "not-allowed", "error": "This is no request that bookbot can read."})
        self.request_version = self.protocol_version  # With "HTTP/0.9" the status line and headers are left out.
        self.send_response_only(code)
        for name, value in (*_safe_headers([("Content-Type", "application/json"), ("Cache-Control", "no-store")]),
                            ("Content-Length", str(len(body))), ("Connection", "close")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode("ascii"))

    def log_message(self, format: str, *args) -> None:
        """Nothing: the line of the standard library has the whole address. HouseholdApp logs the route."""


class HouseholdServer(ThreadingMixIn, WSGIServer):
    """The HTTP server of the standard library, on 127.0.0.1 only, with one thread for each connection."""

    daemon_threads = True  # A quiet connection does not hold the end up. bookbot.launch waits for a write that runs.
    # Elsewhere this only lets a new server start while old connections of the port fade. On Windows it would let two
    # servers share the port.
    allow_reuse_address = sys.platform != "win32"
    allow_reuse_port = False
    request_queue_size = 64

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:  # Windows: no other program can take the port of a running server.
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        TCPServer.server_bind(self)  # Not the one of HTTPServer: it asks the network for the name of the computer.
        self.server_name, self.server_port = HOST, self.server_address[1]
        self.setup_environ()

    def shutdown_request(self, request) -> None:
        """Close a connection. A body that nobody read makes the system cut the connection, and the client can then
        lose the answer. So say that the answer is done, and throw a little of the rest away first."""
        with contextlib.suppress(OSError):
            request.shutdown(socket.SHUT_WR)
            request.settimeout(LINGER_SECONDS)
            end, left = time.monotonic() + LINGER_SECONDS, LINGER_BYTES
            while left > 0 and time.monotonic() < end:
                chunk = request.recv(min(left, 65536))
                if not chunk:
                    break
                left -= len(chunk)
        self.close_request(request)

    def handle_error(self, request, client_address) -> None:
        """A connection that broke or was silent for too long. The standard library writes a traceback here."""
        kind = sys.exc_info()[0]
        log.info("a connection ended: %s", kind.__name__ if kind else "?")


def make_server(app: HouseholdApp) -> HouseholdServer:
    """The server for the app, bound to 127.0.0.1 and its port, not serving yet. OSError: the port is taken."""
    server = HouseholdServer((HOST, app.port), _Request)
    server.set_app(app)
    return server
