"""Central TLS and HTTP transport helpers (bookbot.net) and their integration across connectors and update."""

import http.server
import ssl
import threading
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import bookbot
from bookbot import net, update
from bookbot.connectors import prices, simplefin
from bookbot.connectors.simplefin import HttpRequest


def _sample_ca_pem() -> bytes:
    """Return an existing readable CA bundle PEM from Python's default SSL paths."""
    paths = ssl.get_default_verify_paths()
    for candidate in (paths.cafile, paths.openssl_cafile):
        if candidate and Path(candidate).is_file():
            return Path(candidate).read_bytes()
    pytest.skip("no system CA bundle file found on this host")


def test_ca_bundle_precedence_and_fail_closed(tmp_path):
    assert net.ca_bundle({}) is None
    missing = tmp_path / "missing.pem"
    empty = tmp_path / "empty.pem"
    empty.write_bytes(b"")
    folder = tmp_path / "dir.pem"
    folder.mkdir()
    bad_pem = tmp_path / "bad.pem"
    bad_pem.write_text("not a pem file\n", encoding="utf-8")
    good = tmp_path / "good.pem"
    good.write_bytes(_sample_ca_pem())

    # BOOKBOT_CA_BUNDLE takes precedence over SSL_CERT_FILE.
    assert net.ca_bundle({"BOOKBOT_CA_BUNDLE": str(good), "SSL_CERT_FILE": str(missing)}) == good
    assert net.ca_bundle({"SSL_CERT_FILE": str(good)}) == good
    assert net.validated_ca_bundle({"BOOKBOT_CA_BUNDLE": str(good)}) == good

    ctx = net.ssl_context({"BOOKBOT_CA_BUNDLE": str(good)})
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2

    for bad, msg in (
        ({"BOOKBOT_CA_BUNDLE": str(missing)}, "missing CA bundle"),
        ({"SSL_CERT_FILE": str(missing)}, "missing CA bundle"),
        ({"BOOKBOT_CA_BUNDLE": str(folder)}, "not a regular file"),
        ({"BOOKBOT_CA_BUNDLE": str(empty)}, "empty CA bundle"),
    ):
        with pytest.raises(net.TLSError, match=msg):
            net.ca_bundle(bad)
        with pytest.raises(net.TLSError, match=msg):
            net.ssl_context(bad)

    with pytest.raises(net.TLSError, match="could not be loaded"):
        net.ssl_context({"BOOKBOT_CA_BUNDLE": str(bad_pem)})
    with pytest.raises(net.TLSError, match="could not be loaded"):
        net.validated_ca_bundle({"BOOKBOT_CA_BUNDLE": str(bad_pem)})


def test_user_agent_header_attached_and_overrides_caller():
    expected = f"bookbot/{bookbot.__version__}"
    assert net.user_agent() == expected
    assert net.USER_AGENT == expected
    headers = net.with_user_agent({"user-agent": "custom/1.0", "Accept": "application/json"})
    assert headers == {"Accept": "application/json", "User-Agent": expected}
    req = net.request("https://example.com/api", headers={"User-Agent": "other"})
    assert req.get_header("User-agent") == expected


def test_build_opener_sets_user_agent_and_fails_closed(tmp_path, monkeypatch):
    missing = tmp_path / "missing.pem"
    monkeypatch.setenv("BOOKBOT_CA_BUNDLE", str(missing))
    with pytest.raises(net.TLSError, match="missing CA bundle"):
        net.build_opener()

    monkeypatch.delenv("BOOKBOT_CA_BUNDLE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(dict(self.headers.items()))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        opener = net.build_opener()
        with opener.open(url, timeout=5) as resp:
            assert resp.read() == b"ok"
    finally:
        server.shutdown()
        server.server_close()
    assert seen and seen[0]["User-Agent"] == f"bookbot/{bookbot.__version__}"


def test_simplefin_prices_and_update_fail_closed_on_missing_ca_bundle(tmp_path, monkeypatch):
    missing = tmp_path / "missing.pem"
    monkeypatch.setenv("BOOKBOT_CA_BUNDLE", str(missing))
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: pytest.fail("should fail before build_opener"))

    with pytest.raises(net.TLSError, match="missing CA bundle"):
        simplefin.urllib_http(HttpRequest("GET", "https://bridge.example.org/accounts", {}, None, 5))

    with pytest.raises(net.TLSError, match="missing CA bundle"):
        prices.prices_http(HttpRequest("GET", "https://api.frankfurter.dev/v2/rates", {}, None, 5))

    with pytest.raises(net.TLSError, match="missing CA bundle"):
        update.releases(lambda *a, **kw: pytest.fail("git should not run with missing CA bundle"))

    with pytest.raises(net.TLSError, match="missing CA bundle"):
        update.install_env(tmp_path / "v", tmp_path)

    # Background look() absorbs TLSError and returns False instead of crashing the server ticker.
    assert update.look(tmp_path / "state", lambda *a, **kw: pytest.fail("git should not run")) is False


def test_update_forwards_valid_ca_bundle(tmp_path, monkeypatch):
    good = tmp_path / "ca.pem"
    good.write_bytes(_sample_ca_pem())
    monkeypatch.setenv("BOOKBOT_CA_BUNDLE", str(good))
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)

    seen_env = {}

    def fake_run(cmd, **kw):
        seen_env.update(kw["env"])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert update.releases(fake_run) == {}
    assert seen_env["GIT_SSL_CAINFO"] == str(good)
    assert seen_env["SSL_CERT_FILE"] == str(good)
    assert seen_env["GIT_USER_AGENT"] == "bookbot"

    inst = update.install_env(tmp_path / "ver", tmp_path)
    assert inst["GIT_SSL_CAINFO"] == str(good)
    assert inst["SSL_CERT_FILE"] == str(good)


def test_ca_bundle_resolves_relative_path_to_absolute(tmp_path, monkeypatch):
    good = tmp_path / "ca.pem"
    good.write_bytes(_sample_ca_pem())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BOOKBOT_CA_BUNDLE", "ca.pem")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)

    expected = good.resolve()
    assert net.ca_bundle() == expected and net.ca_bundle().is_absolute()
    assert net.validated_ca_bundle() == expected and net.validated_ca_bundle().is_absolute()

    seen_env = {}

    def fake_run(cmd, **kw):
        seen_env.update(kw["env"])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert update.releases(fake_run) == {}
    assert seen_env["GIT_SSL_CAINFO"] == str(expected)
    assert seen_env["SSL_CERT_FILE"] == str(expected)
