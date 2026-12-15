"""The MCP server of bookbot: `bookbot mcp serve` and the `bookbot-mcp` command. stdio only. For the owner only.

  bookbot mcp serve [--root DIR] [--read-only]

The MCP client starts this process. It serves the operations of the repo at the root (bookbot's own and the ones of
books.yaml `operations`) as tools:
- An operation that reads is a plain tool (kind `read`).
- An operation that writes is a confirming tool (kind `confirm`, bookbot.mcp.tools.confirming_tool). A dry run runs
  at once. A real write (dry_run false) runs the dry run, then asks the person, through MCP form elicitation, to type
  the word of the operation (for example RUN or REFRESH). The question goes the way of the protocol of the session:
  in the middle of the call up to MCP 2025-11-25, in an InputRequiredResult from 2026-07-28. A client that cannot ask
  gets a refusal, and nothing is written. With --read-only these tools are not there.
- The SDK seals the request_state of a question with a key that the server makes at each start (AES-GCM, ttl
  QUESTION_TTL). A restart ends each open question.
- Each tool says its kind (the `bookbot/kind` key of its `_meta`). The server does not start when a tool has none.
- The root is fixed when the server starts. A tool caller cannot give `root` or `trigger` (see ops.surface_fixed).
- The tools are the operations of the repo on the mcp surface (bookbot.plugins.current(root)). A plugin's operations
  are tools only when books.yaml grants it mcp (`plugins: {<name>: {surfaces: [cli, mcp]}}`); their `_meta` has
  `bookbot/plugin: "<name>@<version>"`. A plugin that fails to load is a line on stderr and a row of `whoami`; the
  server starts without it. With BOOKBOT_PLUGINS_STRICT=1 the server does not start.

The server also gives the prompts of bookbot.mcp.guide (import_statement, review_waiting, edit_transaction,
monthly_summary, undo_last, help_books) and the resource bookbot://glossary: fixed text, for a client that reads no
AGENTS.md (Claude Desktop). They read no data and change nothing.

The server needs `owner:` and `mcp:` in books.yaml. It takes the token from the env variable BOOKBOT_MCP_TOKEN, or,
when that is not set, from books.yaml `mcp.token` (a reference such as keychain:bookbot-mcp: see token_from), and
checks it against the token store (bookbot.mcp.auth). In this version a token must be an owner token. A token that
is revoked or expires stops working at the next call. With `mcp: {require_token: false}` the server also starts with
no token. Each call, refusals too, goes into the insert-only audit log (`mcp.audit_db`), with the arguments after
bookbot.security.redact. The `status` of a row: ok or error (the end of a call), asked (a question went to the
person: its first round), pending (a confirmed write starts: written before it runs, so a crash leaves a trace), and
refused (the call did not reach the tool: bad arguments or an unknown tool).
"""

from __future__ import annotations

import asyncio
import contextvars
import datetime as dt
import functools
import inspect
import json
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.request_state import RequestStateSecurity
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from bookbot import __version__, ops, plugins
from bookbot.catalog import load_operations, problems
from bookbot.config import CONFIG_NAME, ConfigError, load_books
from bookbot.mcp import auth, guide, table
from bookbot.mcp.confirm import QUESTION_TTL, AskPerson
from bookbot.mcp.table import KIND_KEY, USER_INTERACTION_KEY, tool_kind
from bookbot.mcp.tools import RESOLVED_ARGS
from bookbot.security import redact

TOKEN_ENV = "BOOKBOT_MCP_TOKEN"
SURFACE = "mcp-stdio"
NO_TOKEN = "none"  # The token id in the audit log when books.yaml lets the server run with no token.
PLUGIN_KEY = "bookbot/plugin"  # The key in the `_meta` of a tool of a plugin: "<name>@<version>".
KINDS = ("read", "dry-run", "confirm")  # The kinds that this server serves. (auth.KINDS also has draft: unused.)
CLI_HINT = ("To write without MCP, the person runs the operation on the command line, with --no-dry-run.")
# What the client reads at initialize: how to talk to the owner, which tools to use, what never to ask. Claude
# Desktop reads no AGENTS.md, so it is all here (bookbot.mcp.guide, with the prompts and the glossary).
INSTRUCTIONS = guide.INSTRUCTIONS

_confirmed: contextvars.ContextVar[str] = contextvars.ContextVar("bookbot_mcp_confirmed", default="")
_call: contextvars.ContextVar[tuple[str, dict] | None] = contextvars.ContextVar("bookbot_mcp_call", default=None)
# (protocol version, client name and version) of the call in progress: AuditedServer.call_tool sets it.
_client: contextvars.ContextVar[tuple[str, str]] = contextvars.ContextVar("bookbot_mcp_client", default=("", ""))


def _audit(settings: auth.McpSettings, **row) -> None:
    """auth.audit with the protocol version and the client (name and version) of the call in progress."""
    protocol, client = _client.get()
    auth.audit(settings, protocol=protocol, client=client, **row)


def client_of(context) -> tuple[str, str]:
    """(the negotiated protocol version, "<name> <version>" of the client) of a call. The client says who it is
    (initialize clientInfo, or the _meta of a 2026-07-28 request): it is a claim, not a proof. Empty when unknown."""
    try:
        protocol = str(context.protocol_version or "")
    except Exception:  # noqa: BLE001  (outside a request)
        protocol = ""
    try:
        info = context.session.client_params.client_info
        client = f"{info.name} {info.version}"
    except Exception:  # noqa: BLE001  (no client info: the client did not give it)
        client = ""
    return redact(protocol)[:40], redact(" ".join(client.split()))[:100]


class StartError(Exception):
    """The server cannot start. The message says what to do."""


# Who calls


def _stamp(path: Path) -> tuple:
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return (None,)


@dataclass
class Caller:
    """The caller of this process. On stdio there is one: the client that started the server with a token.

    The token is checked again at a call when the token store changed or when the token expired, so a revoke works
    with no restart. The token itself stays in memory only."""

    settings: auth.McpSettings
    token: auth.Token | None
    raw: str = field(default="", repr=False)
    stamp: tuple = ()

    @property
    def token_id(self) -> str:
        return self.token.id if self.token else NO_TOKEN

    def check(self) -> None:
        if self.token is None:
            return
        expired = dt.datetime.fromisoformat(self.token.expires_at) <= dt.datetime.now(dt.UTC)
        stamp = _stamp(self.settings.tokens_path)
        if not expired and stamp == self.stamp:
            return
        self.token = _owner_only(auth.verify(self.settings, self.raw))
        self.stamp = stamp


def _owner_only(token: auth.Token) -> auth.Token:
    if token.role != auth.OWNER:
        raise auth.AuthError(f"the token has the role {token.role!r}. This server takes owner tokens only (roles "
                             "come in a later version)")
    return token


def login(settings: auth.McpSettings, token: str | None, require_token: bool = True) -> Caller:
    """The caller for this process. Raise StartError for a bad token, or for no token when one is required. A
    refused login goes into the audit log."""
    try:
        if not token:
            if require_token:
                raise auth.AuthError(f"no token. Set the env variable {TOKEN_ENV}")
            caller = Caller(settings, None)
        else:
            caller = Caller(settings, _owner_only(auth.verify(settings, token)), token, _stamp(settings.tokens_path))
    except auth.AuthError as e:
        auth.audit(settings, token_id="", surface=SURFACE, tool="login", args={}, ok=False, error=str(e))
        raise StartError(f"{e}. Make a token: run `bookbot mcp token mint --name <device> --keychain` in a terminal, "
                         "in the books folder; see docs/mcp.md.") from None
    auth.audit(settings, token_id=caller.token_id, surface=SURFACE, tool="login", args={}, ok=True,
               detail="" if caller.token else "no token: books.yaml has mcp.require_token false")
    return caller


def token_from(books, environ: Mapping[str, str]) -> str | None:
    """The token of this process: the env variable BOOKBOT_MCP_TOKEN, else the reference of books.yaml `mcp.token`
    (keychain:NAME or env:NAME). A value that a client did not expand (`${BOOKBOT_MCP_TOKEN}`) counts as not set.
    StartError when the reference gives nothing."""
    from bookbot.connectors import secrets

    raw = (environ.get(TOKEN_ENV) or "").strip()
    if raw and not raw.startswith("${"):
        return raw
    ref = books.mcp.token
    if not ref:
        return None
    try:
        return secrets.resolve(ref, env=environ, hint="in a terminal, in the books folder, run `bookbot mcp token "
                                                       "mint --name <device> --keychain`")
    except secrets.SecretError as e:
        raise StartError(f"no token: books.yaml mcp.token is {ref}, and {e}") from None


# The guard: token, audit, errors


def _message(e: BaseException) -> str:
    return str(e.args[0]) if isinstance(e, KeyError) and e.args else str(e)


# Refusals of bookbot: their message tells the agent what to do. Any other error is a bug; its type is shown too.
REFUSALS = (ops.OpError, PermissionError, auth.AuthError, ConfigError, KeyError, ValueError, OSError)


def _visible(e: BaseException) -> ToolError:
    """The MCP SDK shows the client the message of a ToolError only. So each error becomes one, after redact."""
    if isinstance(e, ToolError):
        return e
    if isinstance(e, REFUSALS):
        return ToolError(redact(_message(e)))
    return ToolError(f"internal error ({type(e).__name__}): {redact(_message(e))}")


def _outcome(result) -> tuple[bool, str]:
    if isinstance(result, dict) and result.get("ok", True) is False:
        return False, str(result.get("error") or result.get("message_to_agent") or "ok: false")
    return True, ""


def _detail(args: dict, word: str = "") -> str:
    """The arguments of the call for the audit log, after redact. And the word that the person typed, if any."""
    return redact(json.dumps({"args": args, **({"confirmed": word} if word else {})}, sort_keys=True, default=str))


def guarded(fn: Callable, caller: Caller) -> Callable:
    """The tool with the token check, the audit row and visible errors. The signature of fn stays (the SDK reads it)."""
    name = fn.__name__

    def log(args: dict, ok: bool, error: str = "", word: str = "") -> None:
        _audit(caller.settings, token_id=caller.token_id, surface=SURFACE, tool=name, args=args, ok=ok,
               error=redact(error), detail=_detail(args, word))

    def begin(kwargs: dict) -> dict:
        args = {k: v for k, v in kwargs.items() if k not in ("ctx", *RESOLVED_ARGS)}
        try:
            caller.check()
        except auth.AuthError as e:
            _audit(caller.settings, token_id="", surface=SURFACE, tool=name, args=args, ok=False,
                   error=str(e), detail=_detail(args))
            raise ToolError(f"{e}. Nothing ran.") from None
        return args

    def end(args: dict, result=None, error: BaseException | None = None):
        word = _confirmed.get()
        if error is not None:
            log(args, False, _message(error), word)
            if not isinstance(error, (*REFUSALS, ToolError)):
                print(f"bookbot MCP: {name}: {type(error).__name__}: {redact(_message(error))}", file=sys.stderr)
            raise _visible(error) from None
        log(args, *_outcome(result), word)
        return result

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def wrapper(*a, **kw):
            args = begin(kw)
            reset, call = _confirmed.set(""), _call.set((name, args))
            try:
                try:
                    result = await fn(*a, **kw)
                except Exception as e:  # noqa: BLE001  (each error is logged, then raised as a ToolError)
                    return end(args, error=e)
                return end(args, result)
            finally:
                _confirmed.reset(reset)
                _call.reset(call)
    else:
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            args = begin(kw)
            try:
                result = fn(*a, **kw)
            except Exception as e:  # noqa: BLE001  (each error is logged, then raised as a ToolError)
                return end(args, error=e)
            return end(args, result)
    # Python 3.14: functools.wraps does not copy annotations that were set by hand (ops.as_tool sets them). The SDK
    # reads them to build the input schema, so copy the signature and the annotations here.
    sig = inspect.signature(fn, eval_str=True)  # Real types, not the strings of `from __future__ import annotations`.
    cast(Any, wrapper).__signature__ = sig
    wrapper.__annotations__ = {**{p.name: p.annotation for p in sig.parameters.values()
                                  if p.annotation is not inspect.Parameter.empty},
                               **({"return": sig.return_annotation}
                                  if sig.return_annotation is not inspect.Signature.empty else {})}
    return wrapper


# Confirmation by the person


def ask_person(caller: Caller) -> AskPerson:
    """How the confirming tools ask the person (bookbot.mcp.tools). The token is checked before each question. A new
    question gets an audit row (status asked). When the person typed the word, a row with status pending goes in
    before the write runs (if it cannot be written, nothing is written), and the word goes into the row of the end."""

    def asked(tool: str, args: dict, request: str) -> None:
        _audit(caller.settings, token_id=caller.token_id, surface=SURFACE, tool=tool, args=args, ok=True,
               status="asked", detail=redact(json.dumps({"args": args, "request": request}, sort_keys=True, default=str)))

    def confirmed(word: str) -> None:
        name, args = _call.get() or ("", {})
        _audit(caller.settings, token_id=caller.token_id, surface=SURFACE, tool=name, args=args, ok=False,
               status="pending", detail=_detail(args, word))
        _confirmed.set(word)

    return AskPerson(check=caller.check, confirmed=confirmed, asked=asked, hint=CLI_HINT, ttl=QUESTION_TTL)


# The server


kind_of = tool_kind  # The kind of the tool of an operation (bookbot.mcp.table).


_NOTES = {
    "read": "Kind: read. It changes nothing.",
    "dry-run": "Kind: dry-run. It shows what a write would do. It changes nothing.",
    "confirm": ("Kind: confirm. With dry_run true (the default) it changes nothing. With dry_run false the server runs "
                "the dry run, then asks the person to type {word}. Only the person can type it."),
}


class Registrar:
    """Adds each tool to the server with its kind: in the `_meta` of the tool (KIND_KEY), as a read-only hint, and as
    a note in the description. ops.attach calls add_tool. A tool with no kind is an error."""

    def __init__(self, server: MCPServer, registry: Mapping[str, ops.Op], versions: Mapping[str, str] | None = None):
        self.server = server
        self.specs = {s.tool_name: s for s in registry.values()}
        self.kinds: dict[str, str] = {}
        self.versions = dict(versions or {})  # Plugin name -> its version, for the `_meta` of its tools.

    def add_tool(self, fn: Callable, name: str | None = None, description: str | None = None,
                 kind: str | None = None) -> None:
        name = name or fn.__name__
        spec = self.specs.get(name)
        kind = kind or (kind_of(spec) if spec else None)
        if kind not in KINDS:
            raise StartError(f"the tool {name} has no kind. Each tool needs one of: {', '.join(KINDS)}")
        if spec is not None and spec.writes and kind != "confirm":
            raise StartError(f"the tool {name} writes, so its kind must be confirm, not {kind}")
        if kind == "confirm" and not (inspect.iscoroutinefunction(fn) and "ctx" in inspect.signature(fn).parameters):
            raise StartError(f"the tool {name} is of kind confirm, so it must ask the person (async, with ctx)")
        note = _NOTES[kind].format(word=spec.confirm if spec else "the word")
        meta = {KIND_KEY: kind, **({USER_INTERACTION_KEY: True} if kind == "confirm" else {})}
        if spec is not None and spec.plugin != "core":
            meta[PLUGIN_KEY] = f"{spec.plugin}@{self.versions.get(spec.plugin, '')}".rstrip("@")
        self.server.add_tool(fn, name=name, description=f"{description or fn.__doc__ or ''}\n\n{note}".strip(),
                             annotations=ToolAnnotations(read_only_hint=kind != "confirm"), meta=meta)
        self.kinds[name] = kind


class AuditedServer(MCPServer):
    """An MCPServer that also logs a call that does not reach the tool: arguments that fail the input schema, or an
    unknown tool. The guard (guarded) logs every call that reaches the tool."""

    def __init__(self, *args, caller: Caller, **kwargs):
        super().__init__(*args, **kwargs)
        self.caller = caller

    async def call_tool(self, name, arguments, context=None):
        reset = _client.set(client_of(context) if context is not None else ("", ""))
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as e:
            cause = e.__cause__
            if isinstance(cause, ValidationError) or (cause is None and str(e).startswith("Unknown tool")):
                fields = sorted({".".join(str(p) for p in err["loc"]) for err in cause.errors()}) if cause else []
                error = f"bad arguments: {', '.join(fields)}" if cause else "unknown tool"
                args = arguments if isinstance(arguments, dict) else {}
                _audit(self.caller.settings, token_id=self.caller.token_id, surface=SURFACE, tool=str(name)[:100],
                       args=args, ok=False, status="refused", error=error, detail=_detail(args))
            raise
        finally:
            _client.reset(reset)


def mcp_operations(registry: Mapping[str, ops.Op]) -> dict[str, ops.Op]:
    """The operations that the server serves: the ones on the mcp surface (not one for the command line only, not one
    of a plugin that books.yaml does not grant mcp). See bookbot.mcp.table."""
    return {o.name: o for o in table.mcp_operations(registry=registry)}


def build_server(root: Path | str, caller: Caller, read_only: bool = False,
                 registry: Mapping[str, ops.Op] | None = None) -> MCPServer:
    """The MCP server for the repo at root. Call check_kinds on it before it serves."""
    root = Path(root)
    states: list[dict] = []
    versions: dict[str, str] = {}
    if registry is None:
        load_operations(root)
        for line in problems():  # stdout is the MCP channel.
            print(f"bookbot MCP: {line}", file=sys.stderr)
        if problems() and plugins.strict():
            raise StartError(f"a plugin did not load ({plugins.STRICT_ENV}=1). Run `bookbot plugins.doctor`.")
        cat = plugins.current(root)
        registry = mcp_operations(cat.registry)
        states = [{"name": s.name, "status": s.status, "version": s.version, "surfaces": s.surfaces,
                   "errors": s.errors} for s in cat.states.values() if s.enabled]
        versions = {s.name: s.version for s in cat.states.values()}
    registry = dict(registry)
    # A key of this process for request_state (the SDK default, with our ttl). It ends with the process.
    server = AuditedServer("bookbot", instructions=INSTRUCTIONS, version=__version__,
                           request_state_security=RequestStateSecurity.ephemeral(ttl=QUESTION_TTL), caller=caller)
    reg = Registrar(server, registry, versions)
    ops.attach(reg, registry=registry, wrap=lambda fn: guarded(fn, caller), read_only=read_only,
               fixed={"root": str(root)}, confirm=ask_person(caller), context_type=Context)

    def whoami() -> dict:
        """Who this server acts for: the token name, its expiry and the days left (a warning when it ends within 14
        days), read-only mode, the kind of each tool, and the state of each plugin that books.yaml turns on."""
        t = caller.token
        warning = auth.expiry_warning({"id": t.id, "name": t.name, "expires_at": t.expires_at}) if t else ""
        return {"ok": True, "token_id": caller.token_id, "token_name": t.name if t else "",
                "token_expires_at": t.expires_at if t else "",
                "token_days_left": auth.days_left(t.expires_at) if t else None,
                "warnings": [warning] if warning else [], "read_only": read_only,
                "bookbot_version": __version__, "tools": dict(sorted(reg.kinds.items())), "plugins": states}

    reg.add_tool(guarded(whoami, caller), name="whoami", kind="read")
    guide.register(server)  # The prompts and bookbot://glossary: fixed text, no data of the books, no tool.
    return server


async def check_kinds(server: MCPServer, read_only: bool = False) -> dict[str, str]:
    """Each tool of the server and its kind. Raise StartError for a tool with no kind, and for a tool that is not of
    kind read on a read-only server."""
    kinds = {t.name: (t.meta or {}).get(KIND_KEY) for t in await server.list_tools()}
    missing = sorted(n for n, k in kinds.items() if k not in KINDS)
    if missing:
        raise StartError(f"tools with no kind: {', '.join(missing)}. Each tool needs one of: {', '.join(KINDS)}")
    if read_only:
        writes = sorted(n for n, k in kinds.items() if k != "read")
        if writes:
            raise StartError(f"the server is read-only, but these tools are not of kind read: {', '.join(writes)}")
    return cast(dict[str, str], kinds)  # Each kind is one of KINDS now.


def settings_for(root: Path):
    """(books, settings) for the repo at root. StartError when books.yaml has no `owner:` or no `mcp:`."""
    books = load_books(root)
    if books.mcp is None or books.owner is None:
        raise StartError(f"{root / CONFIG_NAME} needs an `owner:` and an `mcp:` section for the MCP server; see "
                         "docs/mcp.md")
    return books, auth.settings_from_config(books)


def repo_root(root: str | Path | None) -> Path:
    """The root that the person gave (it must have a books.yaml), or the repo of the current folder (find_root)."""
    from bookbot.config import find_root

    if root is None:
        return find_root()
    path = Path(root).expanduser().resolve()
    if not (path / CONFIG_NAME).is_file():
        raise StartError(f"no {CONFIG_NAME} in {path}")
    return path


def serve(root: str | Path | None = None, read_only: bool = False, environ: Mapping[str, str] | None = None,
          fallback: bool = True) -> int:
    """Check the token, build the server, check the kinds, then serve on stdio. stdout is the MCP channel, so each
    message goes to stderr. When the server cannot start, the reason goes to stderr and, with fallback, a server with
    the one tool setup_problem serves in its place (bookbot.mcp.problem), so that the client can show the reason.
    Exit code 1 then."""
    environ = os.environ if environ is None else environ
    try:
        folder = repo_root(root)
        books, settings = settings_for(folder)
        caller = login(settings, token_from(books, environ), books.mcp.require_token)
        server = build_server(folder, caller, read_only)
        asyncio.run(check_kinds(server, read_only))
    except Exception as e:  # noqa: BLE001  (each reason, also a bug, goes to the person)
        known = isinstance(e, (StartError, ConfigError, ImportError, OSError, ValueError))  # OSError: UntrustedRoot.
        reason = _message(e) if known else f"{type(e).__name__}: {_message(e)}"
        print(f"bookbot MCP: refusing to start: {redact(reason)}", file=sys.stderr)
        if not fallback:
            return 1
        from bookbot.mcp.problem import serve_problem

        return serve_problem(reason, str(Path(root).expanduser().absolute()) if root else str(Path.cwd()))
    print(f"bookbot MCP: serving {folder} on stdio{' (read-only)' if read_only else ''}", file=sys.stderr)
    server.run("stdio")
    return 0
