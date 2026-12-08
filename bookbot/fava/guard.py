"""The local-only guard of the Fava extensions that change files.

Fava listens on 127.0.0.1 only. These checks stop a web page from another site from calling an endpoint:
  Every request: the Host header must be 127.0.0.1, localhost or [::1], with or without a port, and nothing else
  (LOCAL_HOST). This stops DNS rebinding, where a page from another site gets a name that points to 127.0.0.1 and
  becomes same-origin.
  Every request: no header of a reverse proxy (PROXY_HEADERS). Behind a proxy each request comes from 127.0.0.1, so
  these checks cannot tell a local person from a remote one. Fava must not be behind a proxy.
  A POST also: the body type `application/json`, Sec-Fetch-Site absent or same-origin, and Origin, when present, is
  http with the same host. A page from another site cannot send a JSON body without a preflight request (the browser
  asks first), and Fava answers no preflight, so the browser does not send it. A form or a `text/plain` POST needs no
  preflight: that is why the type is checked. The script of an extension sends JSON through Fava's ctx.api.
  A caller can also ask for a custom header (header, value): the same reason, a stricter check.
"""

import re
from urllib.parse import urlsplit

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
LOCAL_HOST = re.compile(r"^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.I)  # The whole Host value.
PROXY_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP")
JSON_TYPE = "application/json"


def hostname(host: str) -> str:
    """The host part of a Host header value, without the port."""
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0] if ":" in host else host


def _mimetype(value: str | None) -> str:
    """The media type of a Content-Type value, without parameters, in lower case."""
    return (value or "").split(";", 1)[0].strip().lower()


def check(req, post: bool, header: str = "", value: str = "") -> str | None:
    """None when the request may go on, else the reason to refuse it (HTTP 403)."""
    host = req.host or ""
    if not LOCAL_HOST.fullmatch(host):
        return "bad host"
    if any(req.headers.get(h) is not None for h in PROXY_HEADERS):
        return "request through a proxy"
    if not post:
        return None
    if _mimetype(req.headers.get("Content-Type")) != JSON_TYPE:
        return "the body must be JSON (Content-Type: application/json)"
    if header and req.headers.get(header) != value:
        return "missing header"
    if req.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        return "cross-site request"
    origin = req.headers.get("Origin")
    if origin is not None:
        parts = urlsplit(origin)
        if parts.scheme != "http" or parts.netloc != host:
            return "bad origin"
    return None
