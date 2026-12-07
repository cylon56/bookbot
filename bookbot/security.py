"""Keep credentials out of text that is printed, logged or committed.

Best effort. The filters know some forms of a secret: a credential in a URL, a secret query value or header, a value
after a word such as token or password, and some token shapes (TOKEN_SHAPES). A secret in another form passes with no
change. So the filter is the last line, not the only one: a step must not print a secret, and a repo that commits
its run log needs a secret scan before the commit (sources.yaml `pipeline.pre_commit`).
"""

import re

_USERINFO = re.compile(r"://[^/\s:@]+:[^/\s@]+@")  # user:password in a URL.
_BEARER = re.compile(r"(?i)\b(bearer|token|apikey|api_key|secret|password)([=:\s]+)([A-Za-z0-9._~+/=-]{12,})")
# user:password@host with no scheme. The host needs a dot or is localhost, so that "a:b" and mail addresses stay.
_BARE_USERINFO = re.compile(r"(?<![\w:/.@%-])[^\s:@/'\"<>]+:[^\s@/'\"<>]+@(?=(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|localhost)")
# Secret query or form values: access_token=, refresh_token=, client_secret=, api_key=, apikey=, api-key= and ?key=.
_PARAM = re.compile(r"(?i)((?:access_token|refresh_token|client_secret|api[_-]?key)=|[?&]key=)[^&\s\"'<>]+")
# Secret header values: x-api-key and Authorization with Basic, Bearer or Token.
_HEADER_KEY = re.compile(r"(?i)(x-api-key\s*:\s*)[^\s\"']+")
_HEADER_AUTH = re.compile(r"(?i)(authorization\s*:\s*(?:basic|bearer|token)\s+)[^\s\"']+")
# A password after = or :, of any length ("pwd: x"). The value ends at a space, a quote or a separator.
_PASSWORD = re.compile(r"(?i)\b(pwd|passwd|password|passphrase)(\s*[=:]\s*)[^\s\"'<>&,;]+")
# Tokens that have a known shape and no word in front of them.
TOKEN_SHAPES = (
    # A token of the bookbot MCP server: <prefix>_<id>_<secret> (8 hex characters, then 43 of base64url).
    re.compile(r"\b[A-Za-z][A-Za-z0-9]{0,31}_[0-9a-f]{8}_[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"),  # GitHub: ghp_, gho_, ghu_, ghs_, ghr_.
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}"),  # GitHub: a fine-grained personal access token.
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),  # API keys that start with sk- (several model providers).
    # A URL in base64 (it starts "http://" or "https://"), for example a SimpleFIN setup token: the claim URL in base64.
    # Anyone who sees the token first can claim it.
    re.compile(r"\baHR0c(?:HM6Ly|DovL)[A-Za-z0-9+/_-]{8,}={0,2}"),
)


def mask_credentials(text: str) -> str:
    """The text with credentials in URLs, query values and headers, and tokens of a known shape, replaced by ***.
    Best effort: see the module text."""
    text = _USERINFO.sub("://***@", text)
    for shape in TOKEN_SHAPES:
        text = shape.sub("***", text)
    text = _BARE_USERINFO.sub("***@", text)
    text = _PARAM.sub(r"\1***", text)
    text = _HEADER_KEY.sub(r"\1***", text)
    return _HEADER_AUTH.sub(r"\1***", text)


def redact(text: object) -> str:
    """The text with URL credentials, query and header secrets, tokens of a known shape and values after a word
    such as token or password replaced by ***. Best effort: a secret in a form that the filters do not know passes
    with no change (see the module text)."""
    return _PASSWORD.sub(r"\1\2***", _BEARER.sub(r"\1\2***", mask_credentials(str(text))))
