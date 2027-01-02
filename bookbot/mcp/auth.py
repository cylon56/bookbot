"""Tokens and the audit log for an owner-only MCP server.

A server with one identity (the owner) needs no more than this. A token is the only check on who the caller is. A token has
a name (the device), an expiry and a revoke time. It looks like `<prefix>_<id>_<secret>` and is shown once, at mint.

The token store is a YAML file with one record per token: id, name, the sha256 of the secret, created_at, expires_at
and revoked_at. It never holds a secret. Every tool call, refusals too, goes into the mcp_audit table in SQLite. The
table only gets INSERTs: triggers refuse UPDATE and DELETE.

A token record has a `role` (owner, reader or bookkeeper). mint writes it on each new record. An old record with
no `role` key is an owner, so a token file from before roles works as before. A record with a key that this module
does not know (for example `Role` or `roles`) is refused: a wrong spelling must not make an owner.
`allowed(role, kind)` says what a role may do. The library only offers it: a server must call it to use roles. A
server that does not call it gives each valid token all rights.

Every function takes an McpSettings. The settings hold the prefix, the paths and the owner string, so that this
module has no repo facts.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path

import yaml

from bookbot import platform
from bookbot.generated import ignored_folder

SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_audit (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  at          TEXT NOT NULL,
  who         TEXT NOT NULL,
  token_id    TEXT NOT NULL,
  surface     TEXT NOT NULL,
  tool        TEXT NOT NULL,
  args_sha256 TEXT NOT NULL,
  ok          INTEGER NOT NULL,
  error       TEXT NOT NULL DEFAULT '',
  detail      TEXT NOT NULL DEFAULT '',
  status      TEXT NOT NULL DEFAULT '',
  protocol    TEXT NOT NULL DEFAULT '',
  client      TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS mcp_audit_no_update BEFORE UPDATE ON mcp_audit
BEGIN SELECT RAISE(ABORT, 'mcp_audit is insert-only'); END;
CREATE TRIGGER IF NOT EXISTS mcp_audit_no_delete BEFORE DELETE ON mcp_audit
BEGIN SELECT RAISE(ABORT, 'mcp_audit is insert-only'); END;
CREATE TABLE IF NOT EXISTS mcp_revocations (
  token_id   TEXT PRIMARY KEY,
  revoked_at TEXT NOT NULL,
  reason     TEXT NOT NULL DEFAULT ''
);
"""

# Columns that came after the first version of the table: connect() adds them to an old table (ALTER TABLE ADD
# COLUMN is not an UPDATE: the triggers allow it). Old rows have ''.
ADDED_COLUMNS = ("status", "protocol", "client")
STATUSES = ("ok", "error", "pending", "asked", "refused")  # pending: a write starts. asked: a question went out.

FIELDS = ("id", "name", "secret_sha256", "created_at", "expires_at", "revoked_at")
OPTIONAL_FIELDS = ("role",)  # Written and read only when a record has them.
OWNER = "owner"
TOKENS_LOCK = "tokens.lock"  # The lock of the token store, in the run-state folder of the repo (names.lock_dir).
SIDE_LOCK = ".mcp-tokens.lock"  # The lock next to a store with no repo settings (a test, BOOKBOT_MCP_TOKENS).
KINDS = ("read", "dry-run", "draft", "confirm")  # The kinds of tool: see the kind of each tool in the server.
ROLES = {
    "owner": frozenset(KINDS),  # May do all.
    "reader": frozenset({"read"}),
    "bookkeeper": frozenset(KINDS),  # All kinds, but not a change of a closed year (see allowed).
}
DEFAULT_HEADER = """\
# Tokens for the MCP server.
# One record per token. secret_sha256 is the sha256 of the secret. This file never holds a secret.
"""


class AuthError(Exception):
    """No valid token."""


def allowed(role: str | None, kind: str, closed_year: bool = False) -> bool:
    """May a token with this role call a tool of this kind? No role means owner. An unknown role or kind is refused.

    kind is read, dry-run, draft or confirm. closed_year is True when the call would change a closed year (the
    confirm word is then CHANGE <year>). Only the owner may do that.
    """
    kinds = ROLES.get(role or OWNER)
    if kinds is None or kind not in KINDS:
        return False
    if closed_year and (role or OWNER) != OWNER:
        return False
    return kind in kinds


@dataclasses.dataclass(frozen=True)
class Token:
    id: str
    name: str
    expires_at: str
    role: str = OWNER


@dataclasses.dataclass(frozen=True)
class McpSettings:
    """What the token code needs from the repo."""

    prefix: str
    tokens_path: Path
    audit_db: Path
    owner: str
    header: str = DEFAULT_HEADER


def settings_from_config(books, env_tokens: str | None = None, env_db: str | None = None,
                         header: str = DEFAULT_HEADER) -> McpSettings:
    """Settings from a BookSet (bookbot.config). The env values, when set, replace the configured paths."""
    if books.mcp is None or books.owner is None:
        raise ValueError("books.yaml needs an owner: and an mcp: section")
    return McpSettings(
        prefix=books.mcp.token_prefix,
        tokens_path=Path(env_tokens) if env_tokens else books.root / books.mcp.tokens_file,
        audit_db=Path(env_db) if env_db else books.root / books.mcp.audit_db,
        owner=f"{books.owner.name} <{books.owner.email}>",
        header=header,
    )


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


# Token store


def load_tokens(s: McpSettings, path: Path | None = None) -> list[dict]:
    """The token records. A missing file means no tokens."""
    path = Path(path or s.tokens_path)
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rows = (data.get("tokens") or []) if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"{path}: 'tokens' must be a list of records")
    known = {*FIELDS, *OPTIONAL_FIELDS}
    for row in rows:
        unknown = sorted(str(k) for k in row if k not in known)
        if unknown:
            raise ValueError(f"{path}: the token record {row.get('id')!r} has unknown key(s): {', '.join(unknown)} "
                             f"(keys: {', '.join(sorted(known))})")
    return [{k: (None if row.get(k) is None else str(row.get(k))) for k in FIELDS}
            | {k: str(row[k]) for k in OPTIONAL_FIELDS if row.get(k) is not None} for row in rows]


def save_tokens(s: McpSettings, rows: list[dict], path: Path | None = None) -> None:
    """Write the records with an atomic replace. Only the keys in FIELDS, in that order."""
    path = Path(path or s.tokens_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump({"tokens": [{k: row.get(k) for k in FIELDS}
                                      | {k: row[k] for k in OPTIONAL_FIELDS if row.get(k) is not None} for row in rows]},
                          sort_keys=False, default_flow_style=False)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tokens-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(s.header + body)
        platform.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def lock_file(s: McpSettings, path: Path | None = None) -> Path:
    """The lock file of the token store. In a books repo (the first folder above the store with a books.yaml, before
    a .git): ROOT/<names.lock_dir>/tokens.lock, in the run-state folder that is not in git. Else (a store with no
    repo around it): `.mcp-tokens.lock` next to the store."""
    from bookbot.config import CONFIG_NAME, Names, names_of

    store = Path(os.path.abspath(path or s.tokens_path))
    for folder in store.parents:
        if (folder / CONFIG_NAME).is_file():
            try:
                lock_dir = names_of(folder).lock_dir
            except Exception:  # noqa: BLE001  (a books.yaml that does not load: its default folder)
                lock_dir = Names().lock_dir
            return folder / lock_dir / TOKENS_LOCK
        if (folder / ".git").exists():
            break
    return store.parent / SIDE_LOCK


@contextlib.contextmanager
def store_lock(s: McpSettings, path: Path | None = None):
    """Hold an exclusive lock for a read-change-write of the token store, so that two writers do not lose a record.
    The lock is on a lock file of its own (lock_file), not on the store, so it holds across the replace of the store;
    a folder cannot be locked on Windows. It waits for another writer."""
    lock = lock_file(s, path)
    Path(path or s.tokens_path).parent.mkdir(parents=True, exist_ok=True)
    if lock.name == TOKENS_LOCK:
        ignored_folder(lock.parent)  # .ingest/ of the repo: run state, kept out of git.
    platform.require_locks("the lock of the token store")
    f = open(lock, "a+", encoding="utf-8", newline="\n")
    try:
        platform.acquire_lock(f, "the lock of the token store", blocking=True)
        try:
            yield
        finally:
            platform.release_lock(f)
    finally:
        f.close()


def connect(s: McpSettings, path: Path | None = None) -> sqlite3.Connection:
    """Open the audit database. The folder and the table are made if they are missing. A new folder is 0700 and a
    new database 0600 (SQLite gives its -wal and -shm files the mode of the database): the log holds the arguments of
    each call."""
    path = Path(path or s.audit_db)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        with contextlib.suppress(FileExistsError):
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    have = {row[1] for row in db.execute("PRAGMA table_info(mcp_audit)")}
    for column in ADDED_COLUMNS:
        if column not in have:
            db.execute(f"ALTER TABLE mcp_audit ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    return db


# Tokens


def mint(s: McpSettings, name: str, days: int = 90, path: Path | None = None,
         role: str | None = None) -> tuple[str, str]:
    """Create a token. Return (id, token). The token itself is not stored. With no role, the record is an owner.
    The record always has a `role` key."""
    if role is not None and role not in ROLES:
        raise ValueError(f"unknown role {role!r} (roles: {', '.join(ROLES)})")
    name = (name or "").strip()
    if not name:
        raise ValueError("A token needs a name (for example laptop).")
    if days < 1:
        raise ValueError("days must be at least 1")
    token_id = secrets.token_hex(4)
    secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    now = _now()
    with store_lock(s, path):
        rows = load_tokens(s, path)
        while any(r["id"] == token_id for r in rows):
            token_id = secrets.token_hex(4)
        rows.append({"id": token_id, "name": name, "secret_sha256": _hash(secret), "created_at": now.isoformat(),
                     "expires_at": (now + dt.timedelta(days=days)).isoformat(), "revoked_at": None,
                     "role": role or OWNER})
        save_tokens(s, rows, path)
    return token_id, f"{s.prefix}_{token_id}_{secret}"


def revoke_in_db(s: McpSettings, token_id: str, reason: str = "", db_path: Path | None = None) -> None:
    """Persist a token revocation in SQLite ``mcp_revocations`` so running servers reject it immediately."""
    tid = (token_id or "").strip()
    if not tid:
        raise ValueError("token_id must not be empty")
    db = connect(s, db_path)
    try:
        with db:
            db.execute(
                "INSERT INTO mcp_revocations (token_id, revoked_at, reason) VALUES (?, ?, ?) "
                "ON CONFLICT(token_id) DO UPDATE SET revoked_at = excluded.revoked_at, reason = excluded.reason",
                (tid, _now().isoformat(), reason[:200]),
            )
    finally:
        db.close()


def is_revoked_in_db(s: McpSettings, token_id: str, db_path: Path | None = None) -> bool:
    """Return True if ``token_id`` is revoked in SQLite ``mcp_revocations``.

    Never creates a database file if ``audit_db`` does not exist yet.
    """
    target = Path(db_path or s.audit_db)
    if not target.is_file():
        return False
    tid = (token_id or "").strip()
    if not tid:
        return False
    try:
        db = sqlite3.connect(f"{target.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error as e:
        raise AuthError(f"cannot read the revocation database: {e}") from e
    try:
        has = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_revocations'").fetchone()
        if not has:
            return False
        row = db.execute("SELECT 1 FROM mcp_revocations WHERE token_id = ?", (tid,)).fetchone()
        return row is not None
    except sqlite3.Error as e:
        raise AuthError(f"cannot read the revocation database: {e}") from e
    finally:
        db.close()


def list_db_revocations(s: McpSettings, db_path: Path | None = None) -> list[dict]:
    """List persisted revocations from SQLite ``mcp_revocations``."""
    target = Path(db_path or s.audit_db)
    if not target.is_file():
        return []
    db = sqlite3.connect(f"{target.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    try:
        has = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_revocations'").fetchone()
        if not has:
            return []
        rows = db.execute("SELECT token_id, revoked_at, reason FROM mcp_revocations ORDER BY revoked_at, token_id").fetchall()
        return [{"token_id": r[0], "revoked_at": r[1], "reason": r[2]} for r in rows]
    finally:
        db.close()


def verify(s: McpSettings, token: str, path: Path | None = None, now: dt.datetime | None = None) -> Token:
    """Return the token record. Raise AuthError for a bad, expired or revoked token."""
    parts = (token or "").split("_", 2)
    if len(parts) != 3 or parts[0] != s.prefix or not parts[1] or not parts[2]:
        raise AuthError(f"not a {s.prefix} MCP token")
    _, token_id, secret = parts
    try:
        rows = load_tokens(s, path)
    except (OSError, ValueError, yaml.YAMLError) as e:
        raise AuthError(f"cannot read the token store: {e}") from e
    row = next((r for r in rows if r["id"] == token_id), None)
    stored = (row or {}).get("secret_sha256") or "0" * 64
    matches = hmac.compare_digest(stored, _hash(secret))
    if row is None or not matches:
        raise AuthError("invalid token")
    if row["revoked_at"]:
        raise AuthError("token revoked")
    if is_revoked_in_db(s, token_id):
        raise AuthError("token revoked")
    now = now or _now()
    try:
        expires = dt.datetime.fromisoformat(row["expires_at"] or "")
    except ValueError as e:
        raise AuthError("token has no valid expiry") from e
    if expires <= now:
        raise AuthError("token expired")
    role = row.get("role") or OWNER
    if role not in ROLES:
        raise AuthError(f"token has an unknown role {role!r}")
    return Token(token_id, row["name"], row["expires_at"], role)


def list_tokens(s: McpSettings, path: Path | None = None) -> list[dict]:
    """All tokens, without the secret hash."""
    return [{k: v for k, v in r.items() if k != "secret_sha256"} for r in load_tokens(s, path)]


EXPIRY_WARN_DAYS = 14  # A token that ends in fewer days than this gets a warning.
RENEW = ("Renew it in one step, in a terminal in the books folder: `bookbot mcp token renew --name {name} --keychain`. "
         "It makes a new token, puts it in the keychain and revokes {id}.")
MINT = "Make a new one: `bookbot mcp token mint --name {name} --keychain` (in a terminal, in the books folder)."


def days_left(expires_at: str | None, now: dt.datetime | None = None) -> int | None:
    """Days until a token ends, by the calendar (UTC): a token of 90 days has 90 left just after it was made, and the
    day that it ends has 0. Negative: it ended (-1 also when it ended earlier today). None: no valid expiry."""
    try:
        end = dt.datetime.fromisoformat(expires_at or "")
    except ValueError:
        return None
    end = (end if end.tzinfo else end.replace(tzinfo=dt.UTC)).astimezone(dt.UTC)
    now = (now or _now()).astimezone(dt.UTC)
    days = (end.date() - now.date()).days
    return min(days, -1) if end <= now else days


def expiry_warning(row: dict, now: dt.datetime | None = None) -> str:
    """A warning for an active token that ends within EXPIRY_WARN_DAYS. Empty: no warning."""
    if row.get("revoked_at"):
        return ""
    left = days_left(row.get("expires_at"), now)
    if left is None or left < 0 or left >= EXPIRY_WARN_DAYS:
        return ""
    when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
    return (f"The MCP token {row.get('id')} ({row.get('name')}) ends {when} ({str(row.get('expires_at'))[:10]}). "
            + RENEW.format(name=row.get("name") or "laptop", id=row.get("id")))


def expiry_warnings(s: McpSettings, path: Path | None = None, now: dt.datetime | None = None) -> list[str]:
    """The warnings of the token store: each active token that ends soon, and one line when every token has ended
    (the server then refuses each token). No tokens: no warning."""
    now = now or _now()
    rows = load_tokens(s, path)
    out = [w for w in (expiry_warning(r, now) for r in rows) if w]
    alive = [r for r in rows if not r["revoked_at"] and (days_left(r["expires_at"], now) or 0) >= 0
             and days_left(r["expires_at"], now) is not None]
    if rows and not alive:
        out.append("Every MCP token has ended or is revoked, so the MCP server refuses to start. "
                   + MINT.format(name="laptop"))
    return out


def revoke(s: McpSettings, token_id: str, path: Path | None = None) -> bool:
    """Revoke a token. Return False when the id is unknown or already revoked."""
    with store_lock(s, path):
        rows = load_tokens(s, path)
        for r in rows:
            if r["id"] == token_id and not r["revoked_at"]:
                r["revoked_at"] = _now().isoformat()
                save_tokens(s, rows, path)
                if path is None and s.audit_db.is_file():
                    revoke_in_db(s, token_id, reason="revoked")
                return True
    return False


def revoke_named(s: McpSettings, name: str, keep: str = "", path: Path | None = None) -> list[str]:
    """Revoke each active token with this name, except the id `keep`. Return the ids that it revoked, in store
    order. Under one lock of the store, in one save."""
    name = (name or "").strip()
    with store_lock(s, path):
        rows = load_tokens(s, path)
        now = _now().isoformat()
        done = []
        for r in rows:
            if r["name"] == name and r["id"] != keep and not r["revoked_at"]:
                r["revoked_at"] = now
                done.append(r["id"])
        if done:
            save_tokens(s, rows, path)
    return done


def renew_role(s: McpSettings, name: str, path: Path | None = None) -> str:
    """The role of the newest active token with this name: the role that its renewal gets. ValueError when no active
    token has the name (a typo must not make a new token and leave the old one working): the message lists the names
    that are there."""
    name = (name or "").strip()
    rows = load_tokens(s, path)
    alive = [r for r in rows if not r["revoked_at"]]
    mine = [r for r in alive if r["name"] == name]
    if not mine:
        names = sorted({r["name"] for r in alive})
        raise ValueError(f"no active token is named {name!r}, so there is nothing to renew. Active token names: "
                         f"{', '.join(names) or 'none'}. Check the name, or make a new token with `bookbot mcp token "
                         "mint --name <name> --keychain`. Nothing was made or revoked.")
    return mine[-1].get("role") or OWNER


def renew(s: McpSettings, name: str, days: int = 90, path: Path | None = None) -> tuple[str, str, list[str]]:
    """A fresh token for a name, and each older active token of that name revoked. Return (new id, token, the ids
    that it revoked). ValueError when no active token has the name (renew_role). The new token has the role of the
    newest active token of that name. The new one is made first, so a failure in between leaves a token that works."""
    role = renew_role(s, name, path)
    token_id, token = mint(s, name, days=days, path=path, role=role)
    return token_id, token, revoke_named(s, name, keep=token_id, path=path)


def migrate_from_db(s: McpSettings, db: Path, path: Path | None = None) -> list[str]:
    """Copy token records from the old mcp_tokens table of an audit database into the token store.

    The database is opened read only. Records that the store already has are skipped. Return the ids added.
    """
    if not Path(db).exists():
        return []
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_tokens'").fetchone()
        old = con.execute(f"SELECT {', '.join(FIELDS)} FROM mcp_tokens ORDER BY created_at, id").fetchall() \
            if has else []
    finally:
        con.close()
    with store_lock(s, path):
        rows = load_tokens(s, path)
        known = {r["id"] for r in rows}
        added = [dict(zip(FIELDS, r, strict=False)) for r in old if r[0] not in known]
        if added:
            save_tokens(s, rows + added, path)
    return [r["id"] for r in added]


# Audit


def args_digest(args: dict) -> str:
    """The sha256 of the arguments (sorted keys, compact JSON). The audit log stores this, not the arguments."""
    return hashlib.sha256(json.dumps(args, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def audit(s: McpSettings, *, token_id: str, surface: str, tool: str, args: dict, ok: bool, error: str = "",
          detail: str = "", status: str = "", protocol: str = "", client: str = "", path: Path | None = None) -> None:
    """Add one row to mcp_audit. Arguments are stored as a sha256 only (the caller may put them in detail).
    status: one of STATUSES; the default is ok or error, from ok. protocol and client: the negotiated MCP protocol
    version and the name and version that the client gave (a claim of the client). The table is insert-only, so a call that has more
    than one step (a question, then a write that starts, then its end) has a row for each step."""
    status = status or ("ok" if ok else "error")
    if status not in STATUSES:
        raise ValueError(f"unknown audit status {status!r}")
    db = connect(s, path)
    try:
        with db:
            db.execute(
                "INSERT INTO mcp_audit (at, who, token_id, surface, tool, args_sha256, ok, error, detail, status, "
                "protocol, client) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (_now().isoformat(), s.owner if token_id else "", token_id, surface, tool, args_digest(args),
                 int(ok), error[:500], detail[:1000], status, protocol[:40], client[:100]),
            )
    finally:
        db.close()
