"""Cloudflare Access JWT verifier (RS256/ES256 via JWKS, lazy-importing PyJWT).

Requires the optional ``cloud`` extra (``pip install 'bookbot-ledger[cloud]'``). Core installs never import ``jwt``.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from bookbot import net
from bookbot.auth.users import User, UserDirectory
from bookbot.config import AccessConfig

ACCESS_JWT_HEADER = "Cf-Access-Jwt-Assertion"
ALLOWED_ALGORITHMS: tuple[str, ...] = ("RS256", "ES256")
JWKS_MAX_BYTES = 1024 * 1024
REFRESH_COOLDOWN_SECONDS = 30.0
_DOMAIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")


class AccessError(PermissionError):
    """The Cloudflare Access JWT was missing, invalid, expired, or not authorized."""


class AccessConfigError(ValueError):
    """Cloudflare Access configuration is missing, invalid, or unsafe."""


def _import_jwt() -> Any:
    try:
        import jwt  # type: ignore[import-not-found]
        from jwt import algorithms as jwt_algorithms  # type: ignore[import-not-found]
    except ImportError as e:
        raise AccessConfigError(
            "Cloudflare Access JWT verification requires pyjwt[crypto]; install bookbot-ledger[cloud]"
        ) from e
    if not getattr(jwt_algorithms, "has_crypto", False):
        raise AccessConfigError(
            "Cloudflare Access JWT verification requires pyjwt[crypto] (cryptography backend missing); "
            "install bookbot-ledger[cloud]"
        )
    return jwt


def validate_access_config(access: AccessConfig | None, *, surface: Literal["ui", "mcp"]) -> tuple[str, str, str]:
    """Validate Cloudflare Access settings and return ``(issuer, certs_url, expected_aud)``.

    Refuses startup if ``ui_aud`` and ``mcp_aud`` share the same audience value.
    """
    if access is None:
        raise AccessConfigError("hosting.access is required in cloudflare-access mode")
    team_domain = access.team_domain.strip().rstrip("/")
    if not team_domain or "://" in team_domain or "/" in team_domain or not _DOMAIN_RE.fullmatch(team_domain):
        raise AccessConfigError(
            f"hosting.access.team_domain must be a bare hostname (e.g. acme.cloudflareaccess.com), not {access.team_domain!r}"
        )
    ui_aud = access.ui_aud.strip()
    mcp_aud = access.mcp_aud.strip()
    if ui_aud and mcp_aud and ui_aud == mcp_aud:
        raise AccessConfigError("hosting.access.ui_aud and hosting.access.mcp_aud must not be the same audience")
    expected_aud = ui_aud if surface == "ui" else mcp_aud
    if not expected_aud:
        raise AccessConfigError(f"hosting.access.{surface}_aud must be set for the {surface} surface")
    issuer = f"https://{team_domain}"
    certs_url = access.certs_url.strip() or f"{issuer}/cdn-cgi/access/certs"
    return issuer, certs_url, expected_aud


@dataclass(frozen=True)
class AccessClaims:
    """Verified claims extracted from a Cloudflare Access JWT."""

    sub: str
    email: str
    common_name: str
    iss: str
    aud: str | list[str]
    iat: int
    exp: int
    identity_type: Literal["email", "service_token"]


def _default_fetch_jwks(url: str) -> dict[str, Any]:
    opener = net.build_opener()
    req = net.request(url, headers={"Accept": "application/json"})
    try:
        with opener.open(req, timeout=10) as resp:
            raw = resp.read(JWKS_MAX_BYTES + 1)
    except Exception as e:  # noqa: BLE001
        raise AccessError(f"failed to fetch Cloudflare Access JWKS ({type(e).__name__})") from None
    if len(raw) > JWKS_MAX_BYTES:
        raise AccessError("Cloudflare Access JWKS response exceeded size limit")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise AccessError("Cloudflare Access JWKS response is not valid JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise AccessError("Cloudflare Access JWKS response has no keys list")
    return data


class AccessVerifier:
    """Thread-safe RS256/ES256 verifier for Cloudflare Access JWT assertions."""

    def __init__(
        self,
        access: AccessConfig,
        *,
        surface: Literal["ui", "mcp"],
        fetch_jwks: Callable[[str], dict[str, Any]] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.issuer, self.certs_url, self.audience = validate_access_config(access, surface=surface)
        _import_jwt()
        self.surface = surface
        self.ttl = float(access.certs_ttl_seconds)
        self.leeway = int(access.leeway_seconds)
        self._fetch_jwks = fetch_jwks or _default_fetch_jwks
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._keys: dict[str, dict[str, Any]] = {}
        self._fetched_at: float = 0.0

    def _load_keys(self, *, force: bool = False, missing_kid: str = "") -> dict[str, dict[str, Any]]:
        now = self._clock()
        with self._lock:
            stale = not self._keys or (now - self._fetched_at >= self.ttl)
            can_refresh_miss = bool(missing_kid) and (now - self._fetched_at >= REFRESH_COOLDOWN_SECONDS)
            if not force and not stale and not can_refresh_miss:
                return self._keys
            data = self._fetch_jwks(self.certs_url)
            keys_raw = data.get("keys") if isinstance(data, dict) else None
            if not isinstance(keys_raw, list):
                raise AccessError("Cloudflare Access JWKS response has no keys list")
            parsed: dict[str, dict[str, Any]] = {}
            for item in keys_raw:
                if isinstance(item, dict) and isinstance(item.get("kid"), str) and item["kid"]:
                    parsed[item["kid"]] = item
            if not parsed:
                raise AccessError("Cloudflare Access JWKS contained no usable keys")
            self._keys = parsed
            self._fetched_at = now
            return self._keys

    def _resolve_jwk(self, kid: str) -> dict[str, Any]:
        keys = self._load_keys()
        jwk = keys.get(kid)
        if jwk is not None:
            return jwk
        # Key rotation: refresh once if cooldown allows.
        keys = self._load_keys(missing_kid=kid)
        jwk = keys.get(kid)
        if jwk is None:
            raise AccessError("unknown signing key id in Cloudflare Access JWT")
        return jwk

    def verify(self, token: str) -> AccessClaims:
        """Verify a Cf-Access-Jwt-Assertion token and return its validated claims."""
        jwt = _import_jwt()
        raw = (token or "").strip()
        if not raw or raw.count(".") != 2:
            raise AccessError("missing or malformed Cloudflare Access JWT")
        try:
            header = jwt.get_unverified_header(raw)
        except jwt.PyJWTError:
            raise AccessError("malformed Cloudflare Access JWT header") from None
        alg = header.get("alg")
        if alg not in ALLOWED_ALGORITHMS:
            raise AccessError(f"unsupported JWT algorithm {alg!r}")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AccessError("Cloudflare Access JWT header is missing kid")
        jwk_dict = self._resolve_jwk(kid)
        try:
            key = jwt.PyJWK.from_dict(jwk_dict).key
        except Exception:  # noqa: BLE001
            raise AccessError("invalid JWK signing key") from None
        try:
            claims = jwt.decode(
                raw,
                key,
                algorithms=[alg],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={
                    "require": ["exp", "iat", "iss", "aud"],
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_iss": True,
                    "verify_aud": True,
                },
            )
        except jwt.InvalidAudienceError:
            raise AccessError("Cloudflare Access JWT audience mismatch") from None
        except jwt.InvalidIssuerError:
            raise AccessError("Cloudflare Access JWT issuer mismatch") from None
        except jwt.PyJWTError as e:
            raise AccessError(f"invalid Cloudflare Access JWT: {type(e).__name__}") from None
        now = self._clock()
        iat = claims.get("iat")
        exp = claims.get("exp")
        if not isinstance(iat, (int, float)) or not isinstance(exp, (int, float)):
            raise AccessError("Cloudflare Access JWT has invalid iat/exp claims")
        if isinstance(iat, bool) or isinstance(exp, bool):
            raise AccessError("Cloudflare Access JWT has invalid iat/exp claims")
        if float(exp) + self.leeway < now:
            raise AccessError("Cloudflare Access JWT has expired")
        if float(iat) > now + self.leeway:
            raise AccessError("Cloudflare Access JWT issued in the future")
        email = str(claims.get("email") or "").strip().lower()
        common_name = str(claims.get("common_name") or "").strip()
        if not email and not common_name:
            raise AccessError("Cloudflare Access JWT contains neither email nor common_name")
        identity_type: Literal["email", "service_token"] = "email" if email else "service_token"
        return AccessClaims(
            sub=str(claims.get("sub") or ""),
            email=email,
            common_name=common_name,
            iss=str(claims.get("iss") or ""),
            aud=claims.get("aud", ""),
            iat=int(iat),
            exp=int(exp),
            identity_type=identity_type,
        )

    def authenticate(self, token: str, directory: UserDirectory) -> tuple[AccessClaims, User]:
        """Verify ``token`` and resolve it to an enabled user in ``directory``."""
        claims = self.verify(token)
        user = directory.lookup(email=claims.email, common_name=claims.common_name)
        if user is None:
            raise AccessError("authenticated identity is not authorized in users directory")
        return claims, user
