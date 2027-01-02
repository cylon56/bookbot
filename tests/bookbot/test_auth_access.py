"""Tests for Cloudflare Access JWT verifier (RS256/ES256) and multi-user RBAC directory."""

from __future__ import annotations

import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from bookbot.auth import (
    AccessConfigError,
    AccessError,
    AccessVerifier,
    UserDirectory,
    validate_access_config,
)
from bookbot.config import AccessConfig, ConfigError


def _make_rsa_key(kid: str):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
    return priv, jwk


def _make_ec_key(kid: str):
    priv = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(priv.public_key()))
    jwk.update({"kid": kid, "use": "sig", "alg": "ES256"})
    return priv, jwk


def _sign(priv, alg: str, kid: str, claims: dict) -> str:
    return jwt.encode(claims, priv, algorithm=alg, headers={"kid": kid})


def _access_cfg(**overrides) -> AccessConfig:
    data = {
        "team_domain": "acme.cloudflareaccess.com",
        "ui_aud": "ui-aud-123",
        "mcp_aud": "mcp-aud-456",
        "certs_ttl_seconds": 3600,
        "leeway_seconds": 60,
    }
    data.update(overrides)
    return AccessConfig(**data)


def test_validate_access_config_refuses_shared_audience():
    bad = AccessConfig.model_construct(
        team_domain="acme.cloudflareaccess.com",
        ui_aud="same-aud",
        mcp_aud="same-aud",
        certs_url="",
        certs_ttl_seconds=3600,
        leeway_seconds=60,
    )
    with pytest.raises(AccessConfigError, match="must not be the same audience"):
        validate_access_config(bad, surface="ui")
    with pytest.raises(AccessConfigError, match="must not be the same audience"):
        validate_access_config(bad, surface="mcp")

    with pytest.raises(AccessConfigError, match="bare hostname"):
        validate_access_config(_access_cfg(team_domain="https://acme.cloudflareaccess.com"), surface="ui")

    with pytest.raises(AccessConfigError, match="mcp_aud must be set"):
        validate_access_config(_access_cfg(mcp_aud=""), surface="mcp")


def test_verify_rs256_and_es256_claims():
    now = 1_700_000_000
    rsa_priv, rsa_jwk = _make_rsa_key("rsa-1")
    ec_priv, ec_jwk = _make_ec_key("ec-1")
    jwks = {"keys": [rsa_jwk, ec_jwk]}

    verifier = AccessVerifier(
        _access_cfg(),
        surface="ui",
        fetch_jwks=lambda _url: jwks,
        clock=lambda: float(now),
    )

    rsa_tok = _sign(rsa_priv, "RS256", "rsa-1", {
        "sub": "user-1",
        "email": "Alice@Example.com",
        "iss": "https://acme.cloudflareaccess.com",
        "aud": "ui-aud-123",
        "iat": now - 10,
        "exp": now + 600,
    })
    claims = verifier.verify(rsa_tok)
    assert claims.email == "alice@example.com"
    assert claims.identity_type == "email"

    ec_tok = _sign(ec_priv, "ES256", "ec-1", {
        "sub": "svc-1",
        "common_name": "runner.example.com",
        "iss": "https://acme.cloudflareaccess.com",
        "aud": ["ui-aud-123"],
        "iat": now - 5,
        "exp": now + 300,
    })
    svc_claims = verifier.verify(ec_tok)
    assert svc_claims.common_name == "runner.example.com"
    assert svc_claims.identity_type == "service_token"


def test_verify_rejects_bad_tokens():
    now = int(time.time())
    rsa_priv, rsa_jwk = _make_rsa_key("rsa-1")
    other_priv, _ = _make_rsa_key("rsa-1")
    verifier = AccessVerifier(
        _access_cfg(),
        surface="ui",
        fetch_jwks=lambda _url: {"keys": [rsa_jwk]},
        clock=lambda: float(now),
    )
    base = {
        "sub": "u1",
        "email": "alice@example.com",
        "iss": "https://acme.cloudflareaccess.com",
        "aud": "ui-aud-123",
        "iat": now - 10,
        "exp": now + 600,
    }

    with pytest.raises(AccessError):
        verifier.verify("")
    with pytest.raises(AccessError, match="expired"):
        verifier.verify(_sign(rsa_priv, "RS256", "rsa-1", {**base, "exp": now - 120}))
    with pytest.raises(AccessError, match="future"):
        verifier.verify(_sign(rsa_priv, "RS256", "rsa-1", {**base, "iat": now + 120}))
    with pytest.raises(AccessError, match="issuer"):
        verifier.verify(_sign(rsa_priv, "RS256", "rsa-1", {**base, "iss": "https://evil.example.com"}))
    with pytest.raises(AccessError, match="audience"):
        verifier.verify(_sign(rsa_priv, "RS256", "rsa-1", {**base, "aud": "mcp-aud-456"}))
    with pytest.raises(AccessError, match="invalid Cloudflare Access JWT"):
        verifier.verify(_sign(other_priv, "RS256", "rsa-1", base))
    with pytest.raises(AccessError, match="unsupported JWT algorithm"):
        verifier.verify(jwt.encode(base, "secret-key-bytes-32-bytes-long!!", algorithm="HS256", headers={"kid": "rsa-1"}))
    with pytest.raises(AccessError, match="neither email nor common_name"):
        no_id = {k: v for k, v in base.items() if k != "email"}
        verifier.verify(_sign(rsa_priv, "RS256", "rsa-1", no_id))


def test_jwks_refresh_on_key_rotation():
    clock = [1_700_000_000.0]
    priv1, jwk1 = _make_rsa_key("kid-1")
    priv2, jwk2 = _make_rsa_key("kid-2")
    current = [{"keys": [jwk1]}]
    calls = [0]

    def fetch(_url: str):
        calls[0] += 1
        return current[0]

    verifier = AccessVerifier(_access_cfg(), surface="ui", fetch_jwks=fetch, clock=lambda: clock[0])

    tok1 = _sign(priv1, "RS256", "kid-1", {
        "sub": "u1",
        "email": "alice@example.com",
        "iss": "https://acme.cloudflareaccess.com",
        "aud": "ui-aud-123",
        "iat": int(clock[0]) - 5,
        "exp": int(clock[0]) + 600,
    })
    assert verifier.verify(tok1).email == "alice@example.com"
    assert calls[0] == 1

    # Rotate keys after refresh cooldown.
    clock[0] += 60.0
    current[0] = {"keys": [jwk1, jwk2]}
    tok2 = _sign(priv2, "RS256", "kid-2", {
        "sub": "u1",
        "email": "alice@example.com",
        "iss": "https://acme.cloudflareaccess.com",
        "aud": "ui-aud-123",
        "iat": int(clock[0]) - 5,
        "exp": int(clock[0]) + 600,
    })
    assert verifier.verify(tok2).email == "alice@example.com"
    assert calls[0] == 2


def test_user_directory_roles_entities_and_validation(tmp_path):
    users_file = tmp_path / "users.yaml"
    users_file.write_text(
        "users:\n"
        "  - email: Alice@Example.com\n"
        "    roles: [owner]\n"
        "    entities: ['*']\n"
        "  - email: bob@example.com\n"
        "    roles: [bookkeeper]\n"
        "    entities: [acme]\n"
        "  - email: carol@example.com\n"
        "    roles: [viewer]\n"
        "    entities: [beta]\n"
        "  - email: dave@example.com\n"
        "    roles: [cfo]\n"
        "    entities: [acme, beta]\n"
        "  - common_name: sync.example.com\n"
        "    roles: [automation]\n"
        "    entities: [acme]\n"
        "  - email: disabled@example.com\n"
        "    roles: [owner]\n"
        "    entities: ['*']\n"
        "    enabled: false\n",
        encoding="utf-8",
    )
    directory = UserDirectory.from_file(users_file, known_books=["acme", "beta"])

    alice = directory.lookup(email="alice@example.com")
    assert alice is not None and alice.allows_book("acme") and alice.can_query() and alice.can_upload_inbox()
    assert alice.allows_mcp("confirm", closed_year=True)

    bob = directory.lookup(email="bob@example.com")
    assert bob is not None and bob.allows_book("acme") and not bob.allows_book("beta")
    assert bob.can_query() and bob.can_upload_inbox()
    assert bob.allows_mcp("confirm") and not bob.allows_mcp("confirm", closed_year=True)

    carol = directory.lookup(email="carol@example.com")
    assert carol is not None and not carol.can_query() and not carol.can_upload_inbox()
    assert carol.allows_mcp("read") and not carol.allows_mcp("dry-run")

    dave = directory.lookup(email="dave@example.com")
    assert dave is not None and dave.can_query() and not dave.can_upload_inbox()
    assert dave.allows_mcp("dry-run") and not dave.allows_mcp("confirm")

    svc = directory.lookup(common_name="sync.example.com")
    assert svc is not None and svc.allows_book("acme") and not svc.allows_book("beta")
    assert svc.allows_mcp("dry-run") and not svc.allows_mcp("confirm")

    assert directory.lookup(email="disabled@example.com") is None

    # Unknown entity fails closed.
    with pytest.raises(ConfigError, match="unknown entity"):
        UserDirectory.from_file(users_file, known_books=["acme"])

    # Duplicate email fails closed.
    dup = tmp_path / "dup.yaml"
    dup.write_text(
        "users:\n"
        "  - email: a@example.com\n"
        "    roles: [viewer]\n"
        "    entities: [acme]\n"
        "  - email: A@Example.com\n"
        "    roles: [owner]\n"
        "    entities: ['*']\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="duplicate user email"):
        UserDirectory.from_file(dup, known_books=["acme"])


def test_access_verifier_fails_at_startup_when_pyjwt_missing(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "jwt", None)
    with pytest.raises(AccessConfigError, match="pyjwt"):
        AccessVerifier(_access_cfg(), surface="ui", fetch_jwks=lambda _u: {"keys": []})
