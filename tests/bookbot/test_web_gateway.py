"""Tests for the multi-book role/entity-scoped web gateway and mobile inbox upload."""

from __future__ import annotations

import datetime as dt
import io
import json
import stat
import time
import zipfile
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from flask.testing import Client

from bookbot import config
from bookbot.auth import ACCESS_JWT_HEADER, AccessVerifier, UserDirectory
from bookbot.config import AccessConfig
from bookbot.fava.web_gateway import (
    INBOX_UPLOAD_MAX,
    SESSION_COOKIE,
    BookbotWebApp,
    UploadError,
    detect_inbox_kind,
    store_inbox_upload,
)


def _setup_multibook(tmp_path: Path):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    jwks = {"keys": [jwk]}

    acme_dir = tmp_path / "books" / "acme"
    beta_dir = tmp_path / "books" / "beta"
    acme_dir.mkdir(parents=True)
    beta_dir.mkdir(parents=True)
    (acme_dir / "main.beancount").write_text(
        'option "title" "Acme Corp"\n'
        'option "operating_currency" "USD"\n'
        '2026-01-01 open Assets:Checking USD\n'
        '2026-01-01 open Expenses:Supplies USD\n'
        '2026-01-15 * "Acme Vendor" "<script>alert(1)</script>"\n'
        '  Assets:Checking -10.00 USD\n'
        '  Expenses:Supplies 10.00 USD\n',
        encoding="utf-8",
    )
    (beta_dir / "main.beancount").write_text(
        'option "title" "Beta LLC"\n'
        'option "operating_currency" "USD"\n'
        '2026-01-01 open Assets:Checking USD\n'
        '2026-01-01 open Expenses:Rent USD\n'
        '2026-01-20 * "Beta Landlord" "Monthly rent"\n'
        '  Assets:Checking -500.00 USD\n'
        '  Expenses:Rent 500.00 USD\n',
        encoding="utf-8",
    )
    users_file = tmp_path / "users.yaml"
    users_file.write_text(
        "users:\n"
        "  - email: alice@example.com\n"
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
        "    entities: [acme, beta]\n",
        encoding="utf-8",
    )
    (tmp_path / "books.yaml").write_text(
        "hosting:\n"
        "  mode: cloudflare-access\n"
        "  public_ui_origin: https://books.example.com\n"
        "  bind_host: 127.0.0.1\n"
        "  users_file: users.yaml\n"
        "  access:\n"
        "    team_domain: acme.cloudflareaccess.com\n"
        "    ui_aud: ui-aud-1\n"
        "    mcp_aud: mcp-aud-2\n"
        "books:\n"
        "  acme:\n"
        "    main: books/acme/main.beancount\n"
        "    ledger_dir: books/acme\n"
        "  beta:\n"
        "    main: books/beta/main.beancount\n"
        "    ledger_dir: books/beta\n",
        encoding="utf-8",
    )
    config._load.cache_clear()
    access = AccessConfig(team_domain="acme.cloudflareaccess.com", ui_aud="ui-aud-1", mcp_aud="mcp-aud-2")
    now = int(time.time())
    verifier = AccessVerifier(access, surface="ui", fetch_jwks=lambda _u: jwks, clock=lambda: float(now))
    users = UserDirectory.from_file(users_file, known_books=["acme", "beta"])
    app = BookbotWebApp(tmp_path, mode="cloudflare-access", port=5077, verifier=verifier, users=users)

    def token_for(email: str, aud: str = "ui-aud-1") -> str:
        return jwt.encode(
            {
                "sub": email,
                "email": email,
                "iss": "https://acme.cloudflareaccess.com",
                "aud": aud,
                "iat": now - 5,
                "exp": now + 600,
            },
            priv,
            algorithm="RS256",
            headers={"kid": "k1"},
        )

    return app, token_for


def _make_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("statement.csv", "date,amount\n2026-01-01,-10.00\n")
    return buf.getvalue()


def test_multibook_jwt_entity_scoping_and_viewer_query_block(tmp_path):
    app, token_for = _setup_multibook(tmp_path)
    client = Client(app)
    base_url = "https://books.example.com"

    # Missing assertion rejected.
    resp = client.get("/_bookbot/health", base_url=base_url)
    assert resp.status_code == 401

    # Wrong audience (MCP aud used against UI) rejected.
    resp = client.get(
        "/_bookbot/health",
        base_url=base_url,
        headers={ACCESS_JWT_HEADER: token_for("alice@example.com", aud="mcp-aud-2")},
    )
    assert resp.status_code == 401

    # Bookkeeper Bob sees acme, blocked on beta.
    bob_hdr = {ACCESS_JWT_HEADER: token_for("bob@example.com")}
    r_health = client.get("/_bookbot/health", base_url=base_url, headers=bob_hdr)
    assert r_health.status_code == 200
    assert r_health.get_json()["books"] == ["acme"]
    r_acme = client.get("/acme-corp/income_statement/", base_url=base_url, headers=bob_hdr)
    assert r_acme.status_code == 200
    acme_html = r_acme.get_data(as_text=True)
    assert "Beta LLC" not in acme_html
    assert "beta-llc" not in acme_html
    r_ledger_data = client.get("/acme-corp/api/ledger_data", base_url=base_url, headers=bob_hdr)
    assert r_ledger_data.status_code == 200
    ledger_json_text = r_ledger_data.get_data(as_text=True)
    assert "Beta LLC" not in ledger_json_text
    assert "beta-llc" not in ledger_json_text
    assert r_ledger_data.get_json()["data"]["other_ledgers"] == []
    assert client.get("/beta-llc/income_statement/", base_url=base_url, headers=bob_hdr).status_code == 403

    # Fava journal escapes bank text XSS (no raw <script>alert(1)</script>).
    r_journal = client.get("/acme-corp/journal/", base_url=base_url, headers=bob_hdr)
    assert r_journal.status_code == 200
    body = r_journal.get_data(as_text=True)
    assert "<script>alert(1)</script>" not in body

    # Editor/import/source routes remain closed.
    assert client.get("/acme-corp/editor/", base_url=base_url, headers=bob_hdr).status_code == 403
    assert client.get("/acme-corp/api/source", base_url=base_url, headers=bob_hdr).status_code == 403
    assert client.get("/acme-corp/income_statement/../../beta-llc/income_statement/",
                      base_url=base_url, headers=bob_hdr).status_code == 403

    # Viewer Carol blocked from query routes; allowed on income_statement of beta.
    carol_hdr = {ACCESS_JWT_HEADER: token_for("carol@example.com")}
    assert client.get("/beta-llc/income_statement/", base_url=base_url, headers=carol_hdr).status_code == 200
    assert client.get("/beta-llc/query/", base_url=base_url, headers=carol_hdr).status_code == 403
    assert client.get("/beta-llc/api/query", base_url=base_url, headers=carol_hdr).status_code == 403
    assert client.get("/beta-llc/download-query/query_result.csv", base_url=base_url, headers=carol_hdr).status_code == 403

    # CFO Dave allowed on query routes for both books and sees Beta LLC in other_ledgers.
    dave_hdr = {ACCESS_JWT_HEADER: token_for("dave@example.com")}
    assert client.get("/beta-llc/query/", base_url=base_url, headers=dave_hdr).status_code == 200
    r_dave_data = client.get("/acme-corp/api/ledger_data", base_url=base_url, headers=dave_hdr)
    assert r_dave_data.status_code == 200
    other_names = [item[0] for item in r_dave_data.get_json()["data"]["other_ledgers"]]
    assert "Beta LLC" in other_names


def test_session_cookie_binding_and_inbox_upload_rbac_and_dedup(tmp_path):
    app, token_for = _setup_multibook(tmp_path)
    client = Client(app)
    base_url = "https://books.example.com"

    # Bob gets __Host-bookbot_session cookie with Secure; HttpOnly; SameSite=Lax; no Domain.
    bob_hdr = {ACCESS_JWT_HEADER: token_for("bob@example.com")}
    sess_resp = client.get("/_bookbot/session", base_url=base_url, headers=bob_hdr)
    assert sess_resp.status_code == 200
    bob_csrf = sess_resp.get_json()["csrf"]
    set_cookies = sess_resp.headers.getlist("Set-Cookie")
    assert len(set_cookies) == 1
    sc = set_cookies[0]
    assert sc.startswith(f"{SESSION_COOKIE}=")
    assert "Secure" in sc and "HttpOnly" in sc and "SameSite=Lax" in sc and "Path=/" in sc
    assert "Domain=" not in sc

    # Extract raw cookie value so we can send it with Alice's JWT (mismatch test).
    cookie_pair = sc.split(";", 1)[0]

    # Alice presenting Bob's session cookie MUST be refused (email binding).
    mismatch_resp = client.post(
        "/_bookbot/inbox/upload",
        base_url=base_url,
        data=b"%PDF-1.7\nhello",
        content_type="application/octet-stream",
        headers={
            ACCESS_JWT_HEADER: token_for("alice@example.com"),
            "Cookie": cookie_pair,
            "X-Bookbot-CSRF": bob_csrf,
            "Origin": "https://books.example.com",
        },
    )
    assert mismatch_resp.status_code == 403

    # Viewer and CFO cannot upload to inbox (separate browser cookie jars).
    for denied_email in ("carol@example.com", "dave@example.com"):
        denied_client = Client(app)
        denied_hdr = {ACCESS_JWT_HEADER: token_for(denied_email)}
        d_sess = denied_client.get("/_bookbot/session", base_url=base_url, headers=denied_hdr)
        d_csrf = d_sess.get_json()["csrf"]
        d_resp = denied_client.post(
            "/_bookbot/inbox/upload",
            base_url=base_url,
            data=b"%PDF-1.7\nhello",
            content_type="application/octet-stream",
            headers={**denied_hdr, "X-Bookbot-CSRF": d_csrf, "Origin": "https://books.example.com"},
        )
        assert d_resp.status_code == 403

    # Bob uploads a valid PDF via multipart/form-data -> 201, mode 0600, inbox/<yyyy-mm>/<sha256>.pdf.
    pdf_bytes = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
    r_new = client.post(
        "/_bookbot/inbox/upload",
        base_url=base_url,
        data={"file": (io.BytesIO(pdf_bytes), "receipt.pdf")},
        content_type="multipart/form-data",
        headers={**bob_hdr, "Cookie": cookie_pair, "X-Bookbot-CSRF": bob_csrf, "Origin": "https://books.example.com"},
    )
    assert r_new.status_code == 201
    payload = r_new.get_json()
    assert payload["duplicate"] is False and payload["kind"] == "pdf"
    stored_path = tmp_path / ".ingest" / payload["path"]
    assert stored_path.is_file()
    assert stat.S_IMODE(stored_path.stat().st_mode) == 0o600
    assert payload["path"].startswith("inbox/")

    # Re-upload same PDF -> 200 duplicate=True.
    r_dup = client.post(
        "/_bookbot/inbox/upload",
        base_url=base_url,
        data=pdf_bytes,
        content_type="application/octet-stream",
        headers={
            **bob_hdr,
            "Cookie": cookie_pair,
            "X-Bookbot-CSRF": bob_csrf,
            "Origin": "https://books.example.com",
            "X-Bookbot-Filename": "receipt-copy.pdf",
        },
    )
    assert r_dup.status_code == 200
    assert r_dup.get_json()["duplicate"] is True
    assert r_dup.get_json()["sha256"] == payload["sha256"]

    # Reject HTML disguised as PDF.
    r_bad = client.post(
        "/_bookbot/inbox/upload",
        base_url=base_url,
        data=b"<html><body>evil</body></html>",
        content_type="application/octet-stream",
        headers={
            **bob_hdr,
            "Cookie": cookie_pair,
            "X-Bookbot-CSRF": bob_csrf,
            "Origin": "https://books.example.com",
            "X-Bookbot-Filename": "fake.pdf",
        },
    )
    assert r_bad.status_code == 415


@pytest.mark.parametrize(
    ("data", "filename", "expected_kind"),
    [
        (b"%PDF-1.4\n%", "doc.pdf", "pdf"),
        (_make_zip_bytes(), "bundle.zip", "zip"),
        (b"date,description,amount\n2026-01-01,Coffee,-4.50\n", "bank.csv", "csv"),
        (b"OFXHEADER:100\n<OFX></OFX>\n", "stmt.ofx", "ofx"),
        (b"!Type:Bank\nD01/01/2026\nT-10.00\n^\n", "stmt.qif", "qif"),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, "img.png", "png"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 16, "img.jpg", "jpeg"),
    ],
)
def test_detect_and_store_all_allowed_inbox_formats(tmp_path, data, filename, expected_kind):
    assert detect_inbox_kind(data, filename=filename) == expected_kind
    res, status = store_inbox_upload(
        tmp_path / "state",
        data,
        filename=filename,
        now=dt.datetime(2026, 3, 15, tzinfo=dt.UTC),
    )
    assert status == 201 and res["kind"] == expected_kind
    assert res["path"].startswith("inbox/2026-03/")


def test_inbox_rejects_oversized_and_spoofed():
    with pytest.raises(UploadError) as exc:
        detect_inbox_kind(b"%PDF-" + b"0" * INBOX_UPLOAD_MAX, filename="huge.pdf")
    assert exc.value.status == 413

    with pytest.raises(UploadError):
        detect_inbox_kind(b"%PDF-1.4\n", filename="actually.csv")

    with pytest.raises(UploadError):
        detect_inbox_kind(b"\x7fELF\x02\x01\x01\x00", filename="bin.pdf")
