"""Central TLS and HTTP transport helpers for bookbot.

Honors ``BOOKBOT_CA_BUNDLE`` and ``SSL_CERT_FILE`` (in that order) and fails closed if a configured path is
missing, unreadable, empty, or not valid PEM — never falling back to the system trust store. Attaches
``User-Agent: bookbot/<version>`` to outgoing requests.
"""

from __future__ import annotations

import os
import ssl
import urllib.request
from collections.abc import Iterable, Mapping
from pathlib import Path

from bookbot import __version__

CA_ENV_VARS: tuple[str, ...] = ("BOOKBOT_CA_BUNDLE", "SSL_CERT_FILE")
USER_AGENT = f"bookbot/{__version__}"  # The program and its version. Never a name, a system or a computer.


class TLSError(OSError):
    """A configured TLS / CA bundle could not be used. Fails closed without falling back."""


def user_agent() -> str:
    """Return the default bookbot User-Agent header value."""
    return f"bookbot/{__version__}"


def with_user_agent(headers: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of headers with ``User-Agent`` set to bookbot's versioned agent."""
    base = {k: v for k, v in (headers or {}).items() if k.lower() != "user-agent"}
    base["User-Agent"] = user_agent()
    return base


def ca_bundle(env: Mapping[str, str] | None = None) -> Path | None:
    """Return the configured CA bundle path, or ``None`` if unset.

    Checks ``BOOKBOT_CA_BUNDLE`` then ``SSL_CERT_FILE``. Raises :class:`TLSError` if a configured path is missing,
    not a regular file, empty, or unreadable.
    """
    source = os.environ if env is None else env
    for name in CA_ENV_VARS:
        raw = (source.get(name) or "").strip()
        if not raw:
            continue
        path = Path(raw).resolve()
        if not path.exists():
            raise TLSError(f"{name} points to a missing CA bundle: {raw}")
        if not path.is_file():
            raise TLSError(f"{name} is not a regular file: {raw}")
        try:
            with path.open("rb") as f:
                first = f.read(1)
        except OSError as e:
            raise TLSError(f"{name} CA bundle {raw!r} is not readable: {e.strerror or type(e).__name__}") from None
        if not first:
            raise TLSError(f"{name} points to an empty CA bundle: {raw}")
        return path
    return None


def ssl_context(env: Mapping[str, str] | None = None) -> ssl.SSLContext:
    """Create a TLS 1.2+ SSLContext honoring ``BOOKBOT_CA_BUNDLE`` / ``SSL_CERT_FILE``."""
    bundle = ca_bundle(env)
    try:
        ctx = ssl.create_default_context(cafile=str(bundle)) if bundle is not None else ssl.create_default_context()
    except (OSError, ssl.SSLError) as e:
        raise TLSError(f"CA bundle {str(bundle)!r} could not be loaded: {e}") from None
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def validated_ca_bundle(env: Mapping[str, str] | None = None) -> Path | None:
    """Validate and return the configured CA bundle path (including PEM loading), or ``None`` if unset."""
    bundle = ca_bundle(env)
    if bundle is not None:
        ssl_context(env)
    return bundle


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirect handler that returns 3xx responses without following them."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def build_opener(
    *handlers: urllib.request.BaseHandler,
    env: Mapping[str, str] | None = None,
    headers: Iterable[tuple[str, str]] = (),
) -> urllib.request.OpenerDirector:
    """Build a urllib opener with bookbot's SSLContext and User-Agent header."""
    ctx = ssl_context(env)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), *handlers)
    opener.addheaders = [("User-Agent", user_agent()), *headers]
    return opener


def request(
    url: str,
    *,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
) -> urllib.request.Request:
    """Create a urllib Request with bookbot's User-Agent header attached."""
    return urllib.request.Request(url, data=body, method=method, headers=with_user_agent(headers))
