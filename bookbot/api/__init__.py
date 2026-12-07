"""The public API of bookbot, for plugins and for the code of a repo. Import only from here:

  from bookbot.api import op, OpError, Plugin, Capabilities, load_books, plugin_settings

Every other module of bookbot is internal and can change in any version. bookbot.api.host has the names for code that
runs bookbot itself (its own MCP server or Fava extension), with the same rules.

API_VERSION is (major, minor), apart from the version of the package. A plugin says which one it was built for
(Plugin.api); it loads when the major numbers are the same and its minor number is not higher. A new name: the minor
number goes up. A name that is removed or changes so that a caller breaks: the major number goes up, and only after
the name was in DEPRECATED (a DeprecationWarning on use, which plugins.doctor shows) for at least one minor version of
bookbot. The names in PROVISIONAL (the connector types) may still change in a minor version until bookbot 1.0.

The names load on first use (PEP 562), so `import bookbot.api` is cheap: no Beancount, Fava or MCP. A manifest
imports it.
"""

import importlib
import warnings

from bookbot.plugins import API_VERSION as API_VERSION
from bookbot.plugins import Capabilities as Capabilities
from bookbot.plugins import Plugin as Plugin

_NAMES = {
    # Operations.
    "op": "bookbot.ops:op", "OpError": "bookbot.ops:OpError", "run": "bookbot.ops:run",
    "SURFACES": "bookbot.ops:SURFACES",
    # Config.
    "Book": "bookbot.config:Book", "BookSet": "bookbot.config:BookSet", "load_books": "bookbot.config:load_books",
    "find_root": "bookbot.config:find_root", "ConfigError": "bookbot.config:ConfigError",
    "SecretRef": "bookbot.config:SecretRef", "plugin_settings": "bookbot.plugins:settings",
    # Writing.
    "ledger_lock": "bookbot.write.lock:ledger_lock", "LedgerBusy": "bookbot.write.lock:LedgerBusy",
    "guarded_write": "bookbot.write.guard:guarded_write", "parse_proposed": "bookbot.write.guard:parse_proposed",
    "check_text": "bookbot.write.guard:check_text", "FileBackup": "bookbot.write.guard:FileBackup",
    "WriteRejected": "bookbot.write.guard:WriteRejected",
    "write_generated": "bookbot.generated:write_generated", "replace_file": "bookbot.generated:replace_file",
    "quote": "bookbot.bean:quote",
    # Periods.
    "closed_years": "bookbot.periods.closed:closed_years",
    "last_closed_year": "bookbot.periods.closed:last_closed_year",
    "PeriodPolicy": "bookbot.periods:PeriodPolicy",
    # Rules.
    "Candidate": "bookbot.rules:Candidate", "Format": "bookbot.rules:Format", "Profile": "bookbot.rules:Profile",
    "Rule": "bookbot.rules:Rule", "RuleSet": "bookbot.rules:RuleSet", "RuleError": "bookbot.rules:RuleError",
    "load_yaml": "bookbot.rules:load_yaml", "parse_rules": "bookbot.rules:parse_rules",
    # Safety.
    "redact": "bookbot.security:redact", "mask_credentials": "bookbot.security:mask_credentials",
    # Connectors (provisional).
    "Connector": "bookbot.connectors:Connector", "ConnectorError": "bookbot.connectors:ConnectorError",
    "ImportedTxn": "bookbot.connectors:ImportedTxn", "BalanceObs": "bookbot.connectors:BalanceObs",
    "AccountInfo": "bookbot.connectors:AccountInfo", "Batch": "bookbot.connectors:Batch",
    "Snapshot": "bookbot.connectors:Snapshot", "FetchContext": "bookbot.connectors:FetchContext",
    "PostingOptions": "bookbot.connectors:PostingOptions", "AccountMap": "bookbot.connectors:AccountMap",
}
PROVISIONAL = frozenset({"Connector", "ConnectorError", "ImportedTxn", "BalanceObs", "AccountInfo", "Batch", "Snapshot",
                         "FetchContext", "PostingOptions", "AccountMap"})
DEPRECATED: dict[str, str] = {}  # Name -> what to use instead. One minor version of warnings, then it may go.

__all__ = sorted(["API_VERSION", "Capabilities", "Plugin", "PROVISIONAL", *_NAMES])


def _resolve(names: dict[str, str], deprecated: dict[str, str], module: str, name: str):
    target = names.get(name)
    if target is None:
        raise AttributeError(f"{module} has no {name!r}")
    if name in deprecated:
        warnings.warn(f"{module}.{name} is deprecated: {deprecated[name]}", DeprecationWarning, stacklevel=3)
    path, _, attr = target.partition(":")
    return getattr(importlib.import_module(path), attr)


def __getattr__(name: str):
    value = _resolve(_NAMES, DEPRECATED, __name__, name)
    if name not in DEPRECATED:
        globals()[name] = value  # Later uses skip this function.
    return value


def __dir__():
    return __all__
