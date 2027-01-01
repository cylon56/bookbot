"""Multi-user RBAC directory loaded from users.yaml for hosted bookbot deployments.

Maps Cloudflare Access identities (human ``email`` or service-token ``common_name``) to roles and allowed book IDs:

  users:
    - email: alice@example.com
      roles: [owner]
      entities: ["*"]
    - email: bob@example.com
      roles: [bookkeeper]
      entities: [acme, beta]
    - common_name: ci-sync.example.com
      roles: [automation]
      entities: [acme]
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from bookbot.config import ConfigError

ROLES: tuple[str, ...] = ("viewer", "bookkeeper", "cfo", "owner", "automation")
Role = Literal["viewer", "bookkeeper", "cfo", "owner", "automation"]

_ROLE_MCP_KINDS: dict[str, frozenset[str]] = {
    "owner": frozenset({"read", "dry-run", "draft", "confirm"}),
    "bookkeeper": frozenset({"read", "dry-run", "draft", "confirm"}),
    "cfo": frozenset({"read", "dry-run"}),
    "automation": frozenset({"read", "dry-run"}),
    "viewer": frozenset({"read"}),
}


class UserRecord(BaseModel):
    """One user or service token record in users.yaml."""

    model_config = ConfigDict(extra="forbid")
    email: str = ""
    common_name: str = ""
    roles: list[Role]
    entities: list[str] = Field(default_factory=list)
    enabled: bool = True

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("common_name")
    @classmethod
    def _strip_cn(cls, value: str) -> str:
        return value.strip()

    @field_validator("entities")
    @classmethod
    def _non_blank_entities(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for item in values:
            cleaned = item.strip()
            if not cleaned:
                raise ValueError("entities must not contain blank entries")
            out.append(cleaned)
        return out

    @model_validator(mode="after")
    def _check_identity_and_roles(self) -> UserRecord:
        if not self.email and not self.common_name:
            raise ValueError("a user record must specify at least one of email or common_name")
        if not self.roles:
            raise ValueError("a user record must specify at least one role")
        return self


class UsersFile(BaseModel):
    """Top-level schema for users.yaml."""

    model_config = ConfigDict(extra="forbid")
    users: list[UserRecord] = Field(default_factory=list)


@dataclass(frozen=True)
class User:
    """Resolved authenticated user with normalized roles and entity scopes."""

    email: str
    common_name: str
    roles: frozenset[str]
    entities: frozenset[str]
    enabled: bool = True

    @property
    def identity(self) -> str:
        return self.email or self.common_name

    @property
    def all_entities(self) -> bool:
        return "*" in self.entities

    def allows_book(self, book_id: str) -> bool:
        return bool(book_id) and (self.all_entities or book_id in self.entities)

    def can_query(self) -> bool:
        """True if the user may access Fava's interactive query routes (/query/, /api/query, /download-query/).

        The /<book>/extension/FavaDashboards/query endpoint stays open on authorized books (read-only, book-scoped)
        so starter dashboards continue to work for viewer-only users.
        """
        return bool(self.roles - {"viewer"})

    def can_upload_inbox(self) -> bool:
        """Only bookkeeper and owner roles may upload files to the inbox."""
        return bool(self.roles & {"bookkeeper", "owner"})

    def allows_mcp(self, kind: str, *, closed_year: bool = False) -> bool:
        """True if any role of this user permits calling an MCP tool of ``kind``."""
        if not self.enabled:
            return False
        if closed_year:
            return "owner" in self.roles and kind in _ROLE_MCP_KINDS["owner"]
        return any(kind in _ROLE_MCP_KINDS.get(r, frozenset()) for r in self.roles)


class UserDirectory:
    """In-memory RBAC directory indexed by normalized email and service-token common_name."""

    def __init__(self, users: Iterable[User] = ()) -> None:
        self._by_email: dict[str, User] = {}
        self._by_cn: dict[str, User] = {}
        for user in users:
            if user.email:
                if user.email in self._by_email:
                    raise ConfigError(f"duplicate user email in users directory: {user.email}")
                self._by_email[user.email] = user
            if user.common_name:
                if user.common_name in self._by_cn:
                    raise ConfigError(f"duplicate user common_name in users directory: {user.common_name}")
                self._by_cn[user.common_name] = user

    @classmethod
    def from_file(cls, path: Path | str, *, known_books: Iterable[str] | None = None) -> UserDirectory:
        """Load and validate users.yaml. Rejects duplicate identities and unknown entity IDs."""
        target = Path(path)
        if not target.is_file():
            raise ConfigError(f"{target}: users file does not exist")
        try:
            raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise ConfigError(f"{target}: not valid YAML: {' '.join(str(e).split())}") from None
        except OSError as e:
            raise ConfigError(f"{target}: cannot read users file: {e.strerror or type(e).__name__}") from None
        if not isinstance(raw, dict):
            raise ConfigError(f"{target}: users file must be a mapping")
        try:
            parsed = UsersFile.model_validate(raw)
        except ValidationError as e:
            details = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'top level'}: {err['msg']}" for err in e.errors())
            raise ConfigError(f"{target}: {details}") from None
        known = frozenset(known_books) if known_books is not None else None
        users: list[User] = []
        for rec in parsed.users:
            if known is not None:
                unknown = sorted(e for e in rec.entities if e != "*" and e not in known)
                if unknown:
                    raise ConfigError(f"{target}: user {rec.email or rec.common_name!r} references unknown "
                                      f"entity id(s): {', '.join(unknown)}")
            users.append(User(
                email=rec.email,
                common_name=rec.common_name,
                roles=frozenset(rec.roles),
                entities=frozenset(rec.entities),
                enabled=rec.enabled,
            ))
        try:
            return cls(users)
        except ConfigError as e:
            raise ConfigError(f"{target}: {e}") from None

    def lookup(self, *, email: str = "", common_name: str = "") -> User | None:
        """Look up an enabled user by normalized lowercase email or exact common_name."""
        norm_email = email.strip().lower()
        if norm_email:
            found = self._by_email.get(norm_email)
            if found is not None:
                return found if found.enabled else None
        norm_cn = common_name.strip()
        if norm_cn:
            found = self._by_cn.get(norm_cn)
            if found is not None:
                return found if found.enabled else None
        return None
