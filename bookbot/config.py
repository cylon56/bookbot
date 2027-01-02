"""The books of a repo, from books.yaml at the repo root. Book facts live here, not in code.

  books:
    biz:
      main: books/biz/main.beancount
      ledger_dir: books/biz
      locks: books/biz/locks.beancount
      dirs: {generated: books/biz/generated}
      files: {targets: books/biz/targets.yaml}

All paths are from the repo root. Code reads them here, so a move of a book is a change of books.yaml.
"""

import os
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)

CONFIG_NAME = "books.yaml"
# Not a book id: the top-level keys of the snapshot file that record the versions that wrote it (bookbot.snapshot).
RESERVED_BOOK_IDS = ("bookbot_version", "beancount_version")
TRUST_ENV = "BOOKBOT_TRUST_ROOT"  # Set it to 1 to use a books.yaml that another user owns.
HOSTED_ENV = "BOOKBOT_HOSTED"  # Set to 1 in a managed container runtime.


def is_hosted(env: Mapping[str, str] | None = None) -> bool:
    """True when running in hosted container mode (BOOKBOT_HOSTED=1)."""
    return (os.environ if env is None else env).get(HOSTED_ENV) == "1"


class UntrustedRoot(PermissionError):
    """The books.yaml that the search found, or its folder, belongs to another user."""


class ConfigError(ValueError):
    """books.yaml cannot be used: bad YAML, an unknown key, or a value of the wrong type. The message names the file
    and each problem."""


class Owner(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    email: str


TOKEN_PREFIX = re.compile(r"[A-Za-z][A-Za-z0-9]{0,31}")


class McpConfig(BaseModel):
    """The MCP server of the repo. A token looks like <token_prefix>_<id>_<secret>."""

    model_config = ConfigDict(extra="forbid")
    token_prefix: str
    tokens_file: str  # In git. It holds hashes only.
    audit_db: str  # SQLite, out of git.
    config_file: str | None = None  # Server settings of the repo (for example push). Optional.
    # False: `bookbot mcp serve` also starts with no token (stdio, one person, one machine). See docs/mcp.md.
    require_token: bool = True
    # Where the server finds its token when the env variable BOOKBOT_MCP_TOKEN is not set: a reference, never the
    # token. keychain:NAME, keychain:SERVICE/ACCOUNT or env:NAME (bookbot.connectors.secrets).
    # `bookbot mcp token mint --name X --keychain` stores a new token there.
    token: str | None = None
    # Which server the clients start: `bookbot` (bookbot-mcp, the default) or `own` (a server of the repo, built on
    # bookbot.api.host). Only `bookbot doctor` reads it: then a client that starts another command is fine, and the
    # token is the one at `token` (the own server reads its own env variable, not BOOKBOT_MCP_TOKEN).
    server: Literal["bookbot", "own"] = "bookbot"

    @field_validator("token")
    @classmethod
    def _token_ref(cls, value: str | None) -> str | None:
        from bookbot.connectors.secrets import SecretError, check_ref

        if value is None:
            return None
        try:
            return check_ref(value)
        except SecretError as e:
            raise ValueError(f"{e}. Never put the token itself in books.yaml") from None

    @field_validator("token_prefix")
    @classmethod
    def _prefix(cls, value: str) -> str:
        """A letter, then up to 31 letters and digits. A `_` would split the token in the wrong place, so no token
        would ever be valid. The redact filter knows this shape (bookbot.security.TOKEN_SHAPES)."""
        if not TOKEN_PREFIX.fullmatch(value):
            raise ValueError(f"token_prefix is a letter, then up to 31 letters or digits (no '_', '-' or space), "
                             f"not {value!r}")
        return value


class Check(BaseModel):
    """A check of the repo that is a command (for example the targets check). Exit 0 means that it passed."""

    model_config = ConfigDict(extra="forbid")
    id: str
    run: list[str]
    books: list[str] = Field(default_factory=list)  # Empty: all books.


class Task(BaseModel):
    """A named command of the repo (`bookbot task.run`). Not for commands that fetch, send or move money."""

    model_config = ConfigDict(extra="forbid")
    id: str
    run: list[str]
    help: str
    writes: bool = False  # True: the task changes files. It runs only with dry_run false.
    timeout: int = 900  # Seconds.


class Provenance(BaseModel):
    """How the entries of a book say who posted them. For the determinism report."""

    model_config = ConfigDict(extra="forbid")
    rule_key: str = "rule"  # Metadata key that names the rule that posted the entry.
    decided_rules: list[str] = Field(default_factory=list)  # Rule values that mean "a person decided this line".
    learned_rules: list[str] = Field(default_factory=list)  # Rule values that mean "posted from earlier decisions".
    decision_keys: list[str] = Field(default_factory=list)  # Metadata keys that record a decision of a person.


class Names(BaseModel):
    """Names that a repo may set (books.yaml `names`). Each default is a value that a repo in use has, so a rename is
    a decision of the repo. A pure default (a word that any repo can keep) does not belong here: it stays in code."""

    model_config = ConfigDict(extra="forbid")
    lock_dir: str = ".ingest"  # The folder of the ledger lock, from the repo root. Not in git.
    lock_file: str = "ledger.lock"
    result_prefix: str = "REFRESH RESULT:"  # The start of the last line of a run. A cloud routine prompt reads it.
    snapshot_file: str = "tests/snapshots/books.json"  # The digests of the closed years.
    # The command that locks a changed year again, with {year} for the year. The year lock shows it when a lock
    # breaks. Empty: the message has no command.
    year_relock_command: str = ""
    # Older names of the env variable that says "a parent process holds the ledger lock". A reader honors them, and
    # a holder sets them for its children, so that a process that runs older code still works. See write/lock.py.
    held_env_legacy: list[str] = Field(default_factory=list)


class FavaConfig(BaseModel):
    """The Fava surface of the repo (books.yaml `fava`). See bookbot.fava.ops_ext."""

    model_config = ConfigDict(extra="forbid")
    writes: bool = False  # True: the Fava extension may run an operation that writes (with its word). Default: dry runs only.
    compact_sidebar: StrictBool = True  # True: collapse Fava's sidebar into its drawer at <=1100px (and keep header/panels compact).


class AccessConfig(BaseModel):
    """Cloudflare Access JWT verification settings for hosted mode (books.yaml `hosting.access`)."""

    model_config = ConfigDict(extra="forbid")
    team_domain: str = ""  # Hostname only, e.g. acme.cloudflareaccess.com.
    ui_aud: str = ""  # Application Audience (AUD) tag for the web UI.
    mcp_aud: str = ""  # Application Audience (AUD) tag for the HTTP MCP endpoint (must differ from ui_aud).
    certs_url: str = ""  # Optional override for the JWKS certs endpoint.
    certs_ttl_seconds: int = Field(default=3600, ge=30, le=86400)
    leeway_seconds: int = Field(default=60, ge=0, le=300)

    @model_validator(mode="after")
    def _distinct_audiences(self) -> "AccessConfig":
        ui = self.ui_aud.strip()
        mcp = self.mcp_aud.strip()
        if ui and mcp and ui == mcp:
            raise ValueError("access.ui_aud and access.mcp_aud must not be the same audience")
        return self


class HostingConfig(BaseModel):
    """Optional cloud hosting settings (books.yaml `hosting`). Defaults keep local mode 100% unchanged."""

    model_config = ConfigDict(extra="forbid")
    mode: Literal["local", "cloudflare-access"] = "local"
    public_ui_origin: str = ""
    public_mcp_origin: str = ""
    bind_host: str = "127.0.0.1"
    access: AccessConfig | None = None
    users_file: str = ""

    @model_validator(mode="after")
    def _check_access(self) -> "HostingConfig":
        if self.mode == "cloudflare-access" and self.access is not None:
            ui = self.access.ui_aud.strip()
            mcp = self.access.mcp_aud.strip()
            if ui and mcp and ui == mcp:
                raise ValueError("hosting.access.ui_aud and hosting.access.mcp_aud must not be the same audience")
        return self


Surface = Literal["cli", "mcp", "api", "ui"]


def _secret_ref(value: str) -> str:
    if not value.startswith(("keychain:", "env:", "file:")) or len(value.split(":", 1)[1].strip()) == 0:
        raise ValueError("a secret is a reference (keychain:NAME, keychain:SERVICE/ACCOUNT, env:NAME or file:PATH), "
                         "never the value itself")
    return value


# A config field that holds a secret takes only a reference to it. A plugin uses it in its config model, so a pasted
# secret in books.yaml is an error at load. bookbot.connectors.secrets resolves a reference.
SecretRef = Annotated[str, AfterValidator(_secret_ref)]


class PluginEntry(BaseModel):
    """One plugin that this repo turns on (books.yaml `plugins: {<name>: {...}}`). An installed plugin that is not
    listed is never imported. `config` is checked by the plugin's own model when the plugin loads (bookbot.plugins)."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True  # False: listed, but never imported.
    version: str = ""  # A version range of the package, for example ">=0.3,<0.4". Empty: any.
    # The surfaces that this repo grants. Not given: the command line only (a plugin bookbot ships: all that its
    # manifest allows). An agent (mcp) or a page (api, ui) gets an operation of a plugin only when it is listed here.
    surfaces: list[Surface] | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class Book(BaseModel):
    """One book: one legal entity or person, one main file."""

    model_config = ConfigDict(extra="forbid")
    id: str
    entity: str = ""
    main: str
    ledger_dir: str
    locks: str = ""  # The locks file. The fingerprints are in locks/<year>.txt next to it. Empty: the book has no year locks.
    accounts: dict[str, str] = Field(default_factory=dict)  # Role -> account, for example owner_draws.
    rules: list[str] = Field(default_factory=list)
    dirs: dict[str, str] = Field(default_factory=dict)  # Name -> path of a folder of this book. See dir().
    files: dict[str, str] = Field(default_factory=dict)  # Name -> path of a config file of this book. See file().
    provenance: Provenance = Field(default_factory=Provenance)
    root: Path = Path(".")

    def path(self, rel: str) -> Path:
        return self.root / rel

    @property
    def main_path(self) -> Path:
        return self.root / self.main

    @property
    def ledger_path(self) -> Path:
        """The folder of the ledger files of this book."""
        return self.root / self.ledger_dir

    @property
    def locks_path(self) -> Path | None:
        """The locks file, or None for a book with no year locks."""
        return self.root / self.locks if self.locks else None

    @property
    def rules_paths(self) -> list[Path]:
        return [self.root / r for r in self.rules]

    def dir(self, name: str) -> Path:
        """The path of a named folder of this book (books.yaml `dirs`). An unknown name is a config error."""
        try:
            return self.root / self.dirs[name]
        except KeyError:
            raise KeyError(f"book {self.id}: no folder named {name!r} in {CONFIG_NAME} "
                           f"(dirs: {', '.join(sorted(self.dirs)) or 'none'})") from None

    def file(self, name: str) -> Path:
        """The path of a named config file of this book (books.yaml `files`). An unknown name is a config error."""
        try:
            return self.root / self.files[name]
        except KeyError:
            raise KeyError(f"book {self.id}: no file named {name!r} in {CONFIG_NAME} "
                           f"(files: {', '.join(sorted(self.files)) or 'none'})") from None

    def require_accounts(self, *roles: str) -> dict[str, str]:
        """The accounts for the roles that code needs. A missing role fails at once, with the names of all that miss."""
        missing = [r for r in roles if r not in self.accounts]
        if missing:
            raise KeyError(f"book {self.id}: no account for the role(s) {', '.join(map(repr, missing))} in {CONFIG_NAME}")
        return {r: self.accounts[r] for r in roles}

    def account(self, role: str) -> str:
        """The account for a role. A missing role is a config error, not a default."""
        try:
            return self.accounts[role]
        except KeyError:
            raise KeyError(f"book {self.id}: no account for the role {role!r} in {CONFIG_NAME}") from None


class BookSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: Path
    owner: Owner | None = None
    mcp: McpConfig | None = None
    checks: list[Check] = Field(default_factory=list)
    operations: list[str] = Field(default_factory=list)  # Modules of the repo that register operations.
    plugins: dict[str, PluginEntry] = Field(default_factory=dict)  # Installed plugins that this repo turns on.
    tasks: list[Task] = Field(default_factory=list)
    names: Names = Field(default_factory=Names)
    fava: FavaConfig = Field(default_factory=FavaConfig)
    hosting: HostingConfig = Field(default_factory=HostingConfig)
    facts: dict[str, str] = Field(default_factory=dict)  # Public facts of the owner that code needs (a key id, an address).
    books: dict[str, Book]

    def fact(self, name: str) -> str:
        """A fact of books.yaml `facts`. A missing fact is a config error that names the fact and the file."""
        try:
            return self.facts[name]
        except KeyError:
            raise KeyError(f"no fact {name!r} in {CONFIG_NAME} (facts: {', '.join(sorted(self.facts)) or 'none'})") from None

    def __getitem__(self, book_id: str) -> Book:
        try:
            return self.books[book_id]
        except KeyError:
            raise KeyError(f"no book {book_id!r} in {CONFIG_NAME} (books: {', '.join(self.books)})") from None

    def __iter__(self):
        return iter(self.books.values())


def _home() -> Path | None:
    try:
        return Path.home().resolve()
    except (OSError, RuntimeError):
        return None


def _profile() -> Path | None:
    """The folder of the current user's profile on Windows: USERPROFILE, else Path.home()."""
    value = os.environ.get("USERPROFILE")
    try:
        return Path(value).resolve() if value else Path.home().resolve()
    except (OSError, RuntimeError):
        return None


def _inside(path: Path, folder: Path) -> bool:
    """True when path is folder or below it. Windows paths do not depend on case, so the parts are compared casefolded."""
    a = [part.casefold() for part in path.parts]
    b = [part.casefold() for part in folder.parts]
    return len(a) >= len(b) and a[:len(b)] == b


def _check_windows(paths: list[Path], what: str) -> None:
    """Windows has no owner id to compare (os.geteuid). A folder inside the user's profile (C:\\Users\\<name>) has
    an ACL that only that user (and the administrators) can write, by default; a folder outside it (C:\\books, a
    share, a USB disk) often lets every user write. So bookbot trusts a path inside the profile and refuses the rest
    (fail closed), with the way out: BOOKBOT_TRUST_ROOT=1."""
    profile = _profile()
    if profile is not None and len(profile.parts) <= 1:  # C:\\ or /: a "profile" that holds every folder.
        raise UntrustedRoot(f"the user profile is a drive root ({profile}), so it says nothing about who can write "
                            f"{what}. Set USERPROFILE to your profile folder, or, if you trust the books folder, set "
                            f"{TRUST_ENV}=1.")
    for path in paths:
        try:
            resolved = Path(path).resolve()
        except (OSError, RuntimeError) as e:  # A path that cannot be resolved is not known to be inside: refuse.
            raise UntrustedRoot(f"cannot resolve {path} ({e}), so bookbot cannot tell whether it is in your user "
                                f"profile and does not use {what}. If you trust this folder, set {TRUST_ENV}=1.") from None
        if profile is None or not _inside(resolved, profile):
            raise UntrustedRoot(
                f"{path} is outside your user profile ({profile or 'not known'}). On Windows bookbot cannot check "
                f"who owns a file, and a folder outside the profile is often writable by other users, so bookbot does "
                f"not use {what}. Move the books into your profile folder, or, if you trust this folder, set "
                f"{TRUST_ENV}=1.")


def _no_owner_ids() -> bool:
    """True on a system with no user ids (Windows)."""
    return not hasattr(os, "geteuid")


def check_owner_file(path: Path, *, explicit_root: bool = False) -> None:
    """Raise UntrustedRoot when the file at path belongs to another user (as check_owner does for books.yaml). For a
    file that names code to import, for example a `connector: package.module:Class` of sources.yaml. On Windows: when
    the file is outside the user's profile (_check_windows).

    In hosted mode (``BOOKBOT_HOSTED=1``), the owner check is skipped only when ``explicit_root=True`` (matching
    ``find_root`` with an explicit root).
    """
    if os.environ.get(TRUST_ENV) == "1" or (explicit_root and is_hosted()):
        return
    geteuid = getattr(os, "geteuid", None)
    if _no_owner_ids() or geteuid is None:
        _check_windows([path], "the code that it names")
        return
    if path.stat().st_uid != geteuid():
        raise UntrustedRoot(f"{path} belongs to another user, so bookbot does not import the code that it names. If "
                            f"you trust it, set {TRUST_ENV}=1.")


def check_owner(folder: Path) -> None:
    """Raise UntrustedRoot when the books.yaml of folder, or the folder, belongs to another user. A books.yaml names
    commands and modules that bookbot runs, so a file that another user can write is not safe to use. On Windows:
    when the folder is outside the user's profile (_check_windows)."""
    if os.environ.get(TRUST_ENV) == "1":
        return
    geteuid = getattr(os, "geteuid", None)
    if _no_owner_ids() or geteuid is None:
        _check_windows([folder / CONFIG_NAME, folder], f"the {CONFIG_NAME} of {folder}: it names commands and "
                       "modules that bookbot runs")
        return
    me = geteuid()
    for path in (folder / CONFIG_NAME, folder):
        if path.stat().st_uid != me:
            raise UntrustedRoot(
                f"{path} belongs to another user, so bookbot does not use the {CONFIG_NAME} of {folder}: it names "
                f"commands and modules that bookbot runs. If you trust this folder, set {TRUST_ENV}=1 or give the "
                "root explicitly.")


def find_root(start: Path | None = None) -> Path:
    """The folder with the books.yaml of the repo.

    A start folder that has a books.yaml is the root: the caller gave it, and it is not checked. In all other cases
    (no start, or a start with no books.yaml) the root is found by a search from the start (default: the current
    folder) upward. The search stops after the first of: the git top level (a folder with a `.git` entry), the home
    folder, the filesystem root. A books.yaml that the search finds must belong to the current user, and its folder
    too (see check_owner): a file of another user on a shared machine is refused with UntrustedRoot."""
    here = Path(start or Path.cwd()).resolve()
    if start is not None and (here / CONFIG_NAME).is_file():
        return here
    skip_owner = start is not None and is_hosted()
    home = _home()
    for folder in (here, *here.parents):
        if (folder / CONFIG_NAME).is_file():
            if not skip_owner:
                check_owner(folder)
            return folder
        if folder == home or (folder / ".git").exists():
            break
    raise FileNotFoundError(f"no {CONFIG_NAME} in {here} or above it (the search stops at the git top level and at "
                            "the home folder)")


def load_books(root: Path | str | None = None) -> BookSet:
    return _load(str(find_root(Path(root) if root else None)))


def _problems(error: ValidationError, where: str = "") -> str:
    return "; ".join(f"{'.'.join(filter(None, (where, *map(str, e['loc'])))) or 'top level'}: {e['msg']}"
                     for e in error.errors())


TOP_KEYS = frozenset(BookSet.model_fields) - {"root"}


@cache
def _load(root: str) -> BookSet:
    path = Path(root) / CONFIG_NAME
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: not valid YAML: {' '.join(str(e).split())}") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("books") or {}, dict):
        raise ConfigError(f"{path}: the file must be a mapping, and `books` a mapping of book ids")
    unknown = sorted(str(k) for k in raw if not isinstance(k, str) or k not in TOP_KEYS)
    if unknown:
        raise ConfigError(f"{path}: unknown top-level key(s): {', '.join(unknown)} "
                          f"(allowed: {', '.join(sorted(TOP_KEYS))})")
    books = {}
    for book_id, spec in (raw.get("books") or {}).items():
        if not isinstance(spec or {}, dict):
            raise ConfigError(f"{path}: books.{book_id}: a book must be a mapping")
        if book_id in RESERVED_BOOK_IDS:
            raise ConfigError(f"{path}: books.{book_id}: this id is reserved (the snapshot file records the versions "
                              f"of bookbot and Beancount under {' and '.join(RESERVED_BOOK_IDS)}). Name the book "
                              "otherwise")
        spec = dict(spec or {})
        fixed = sorted(k for k in ("id", "root") if k in spec)
        if fixed:
            raise ConfigError(f"{path}: books.{book_id}: {', '.join(fixed)}: not a key of a book (the id of a book is "
                              "its key under `books`, and its root is the folder of books.yaml)")
        spec.setdefault("entity", book_id)
        try:
            books[book_id] = Book(id=book_id, root=Path(root), **spec)
        except ValidationError as e:
            raise ConfigError(f"{path}: {_problems(e, f'books.{book_id}')}") from None
    plugins = raw.get("plugins") or {}
    if isinstance(plugins, dict):
        # YAML 1.1 reads a key like `off:` or `yes:` as a boolean. Keep it as "false"/"true", so the file still loads;
        # plugins.doctor says to quote the name.
        plugins = {(k if isinstance(k, str) else str(k).lower()): v for k, v in plugins.items()}
    try:
        # The raw values of books.yaml: pydantic validates them into their models (Names, FavaConfig...).
        fields: dict[str, Any] = {
            "root": Path(root), "owner": raw.get("owner"), "mcp": raw.get("mcp"), "checks": raw.get("checks") or [],
            "operations": raw.get("operations") or [], "plugins": plugins, "tasks": raw.get("tasks") or [],
            "names": raw.get("names") or {}, "fava": raw.get("fava") or {},
            "hosting": raw.get("hosting") or {}, "facts": raw.get("facts") or {},
            "books": books}
        return BookSet(**fields)
    except ValidationError as e:
        raise ConfigError(f"{path}: {_problems(e)}") from None


def names_of(root: Path | str) -> Names:
    """The names of the repo at root. A folder without books.yaml (a test, a tool) gets the defaults."""
    if not (Path(root) / CONFIG_NAME).is_file():
        return Names()
    return _load(str(Path(root))).names
