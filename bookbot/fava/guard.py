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

The household server (bookbot.fava.household_wsgi) has the stricter rules of `household`: it knows its own port, its
pages are its only clients, and a browser sends Sec-Fetch-Site and Origin with each of their POSTs. So a header that is
missing is refused there, and `localhost` is another origin.
"""

import re
from typing import Any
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


# The household server: the headers that only a proxy, a tunnel or a gateway adds, in lower case. By the start of the
# name (a whole family, whatever its next member is called), and by the whole name.
GATEWAY_FAMILIES = ("x-forwarded", "x-original-", "x-rewrite-", "x-real-", "x-envoy-", "x-amzn-", "x-amz-cf-",
                    "x-azure-", "x-appengine-", "x-vercel-", "x-arr-", "cf-", "cloudfront-", "fastly-", "fly-",
                    "tailscale-", "ngrok-")
GATEWAY_HEADERS = frozenset({"forwarded", "via", "x-client-ip", "x-cluster-client-ip", "true-client-ip", "client-ip",
                             "x-host", "x-proxyuser-ip", "x-cloud-trace-context", "x-varnish", "cdn-loop"})


def proxied(headers: Any) -> bool:
    """True when a header says that the request came through a proxy, in any case of its name and with any value."""
    names = [str(name).lower() for name in headers.keys()]
    return any(name in GATEWAY_HEADERS or name.startswith(GATEWAY_FAMILIES) for name in names)


def local_address(port: int) -> str:
    """The one Host of the household server on this port."""
    return f"127.0.0.1:{port}"


def household(headers: Any, port: int, post: bool) -> str | None:
    """None when a request to `/_bookbot/` may go on, else the reason to refuse it (HTTP 403).

    Each request: Host is exactly 127.0.0.1:<port>, there is no header of a proxy, and Sec-Fetch-Site is not
    cross-site. A POST: Origin is there and is exactly http://127.0.0.1:<port>, and Sec-Fetch-Site is same-origin. The
    caller checks the session and its CSRF value too. The reason holds no text of the request."""
    if headers.get("Host") != local_address(port):
        return "bad host"
    if proxied(headers):
        return "request through a proxy"
    site = headers.get("Sec-Fetch-Site")
    if not post:
        return "cross-site request" if (site or "").strip().lower() == "cross-site" else None
    if headers.get("Origin") != f"http://{local_address(port)}":
        return "bad origin"
    return None if site == "same-origin" else "cross-site request"
