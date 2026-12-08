"""bookbot.api is the stable API for plugins and repos. This vector freezes it: a change to a name, to the parameters
of a function or to the fields of a model is a visible diff here, with a CHANGELOG line and an API_VERSION change
(bookbot.api: a new name is minor + 1; a removed or broken name is major + 1, after one minor version in DEPRECATED).
Every other module of bookbot is internal."""

import inspect
import subprocess
import sys
import warnings

import pytest

import bookbot.api as api
import bookbot.api.host as host


def shape(value) -> str:
    """The part of a name that a caller depends on: parameter names, kinds and defaults; field names of a model or a
    dataclass. Not the annotations (their text changes with the Python version)."""
    if inspect.isfunction(value):
        out, star = [], False
        for p in inspect.signature(value).parameters.values():
            if p.kind is p.KEYWORD_ONLY and not star:
                out.append("*")
                star = True
            star = star or p.kind is p.VAR_POSITIONAL
            out.append(str(p.replace(annotation=inspect.Parameter.empty)))
        return "(" + ", ".join(out) + ")"
    if inspect.isclass(value) and hasattr(value, "model_fields"):
        return "model " + " ".join(value.model_fields)
    if inspect.isclass(value) and hasattr(value, "__dataclass_fields__"):
        return "dataclass " + " ".join(value.__dataclass_fields__)
    return "class" if inspect.isclass(value) else type(value).__name__


API = {
    'API_VERSION': 'tuple',
    'AccountInfo': 'dataclass id name connection currency balance balance_date mapped',
    'AccountMap': 'model account invert currency balances',
    'BalanceObs': 'dataclass account_ref on amount currency reported_at',
    'Batch': 'dataclass txns balances accounts alerts seen window_start skipped counts',
    'Book': 'model id entity main ledger_dir locks accounts rules dirs files provenance root',
    'BookSet': 'model root owner mcp checks operations plugins tasks names fava facts books',
    'Candidate': 'model text account category amount date placeholders',
    'Capabilities': 'dataclass writes network secrets subprocess',
    'ConfigError': 'class',
    'Connector': 'class',
    'ConnectorError': 'class',
    'FetchContext': 'dataclass step root days today state_dir secret options now',
    'FileBackup': 'class',
    'Format': 'model name match required extra actions default_action text_name',
    'ImportedTxn': 'dataclass import_id account_ref date amount currency narration payee pending transacted extra',
    'LedgerBusy': 'class',
    'OpError': 'class',
    'PROVISIONAL': 'frozenset',
    'PeriodPolicy': 'class',
    'Plugin': 'dataclass name api summary ops config connectors surfaces capabilities doctor',
    'PostingOptions': 'model book out pending pending_out balances balance_every_days accounts ignore_accounts rules unmatched_out unmatched_in rotation_days timezone',
    'Profile': 'model id text text_join flags money_out amount accounts placeholders',
    'Rule': 'model id match to action extra',
    'RuleError': 'class',
    'RuleSet': 'model profile rules source',
    'SURFACES': 'tuple',
    'SecretRef': '_AnnotatedAlias',
    'Snapshot': 'dataclass connector step fetched_at start days responses alerts skipped',
    'WriteRejected': 'class',
    'check_text': '(text, allowed_custom=(), validators=())',
    'closed_years': '(book)',
    'find_root': '(start=None)',
    'guarded_write': '(files, write, check)',
    'last_closed_year': '(book, default=None)',
    'ledger_lock': "(root, wait=0, purpose='')",
    'load_books': '(root=None)',
    'load_yaml': "(path, fmt, profile, section='rules', data=None)",
    'mask_credentials': '(text)',
    'op': "(name, input, output, *, writes=False, ui='', confirm='BOOK', surfaces=None, cli_only=False, registry=None)",
    'parse_proposed': '(text, allowed_custom=(), validators=())',
    'parse_rules': "(items, fmt, profile, source='rules')",
    'plugin_settings': '(name, root=None)',
    'quote': '(s, *, apostrophe=False, oneline=False, backslash=True)',
    'redact': '(text)',
    'replace_file': '(path, text)',
    'run': '(name, data=None, registry=None)',
    'write_generated': '(path, text, *, dry_run=False)',
}
HOST = {
    'ANSWER_ARG': 'str',
    'API_VERSION': 'tuple',
    'ARGS_MAX': 'int',
    'AskPerson': 'class',
    'AuthError': 'class',
    'Catalog': 'dataclass root registry states problems settings manifests repo_errors',
    'Confirm': 'model confirm',
    'ConfirmationUnavailable': 'class',
    'KIND_KEY': 'str',
    'Op': 'dataclass name fn input output writes help ui confirm surfaces plugin',
    'PLAN_ARG': 'str',
    'Preview': 'dataclass word text data note label',
    'QUESTION_TTL': 'float',
    'Questions': 'class',
    'RESOLVED_ARGS': 'tuple',
    'Token': 'dataclass id name expires_at role',
    'USER_INTERACTION_KEY': 'str',
    'args_digest': '(args)',
    'arguments': '(params, args, *, args_max=2000)',
    'as_tool': '(spec, registry=None, fixed=None)',
    'asking_tool': '(write=None, *, prepare, asker, context_type, name=None, description=None, args_max=2000)',
    'attach': '(server, registry=None, wrap=None, read_only=False, fixed=None, *, confirm=None, context_type=None, unconfirmed_writes=False)',
    'audit_schema': 'str',
    'call': "(name, data=None, *, surface='api', confirm='', registry=None)",
    'can_elicit': '(ctx)',
    'cli': '(argv=None, registry=None)',
    'client_of': '(context)',
    'confirm_schema': '(word)',
    'confirm_word': "(years, book_word='BOOK', change_word='CHANGE {year}')",
    'confirming_tool': '(spec, confirm, context_type, registry=None, defaults=None, fixed=None)',
    'current_catalog': '(root=None, reload=False)',
    'describe': '(registry=None, ui_only=False)',
    'digest': '(data)',
    'fava_guard': "(req, post, header='', value='')",
    'load_catalog': '(root=None)',
    'load_operations': '(root=None)',
    'mcp_operations': '(root=None, *, hidden=(), read_only=False, registry=None)',
    'operations': '(registry=None)',
    'question': "(name, doc, shown, preview, key_digest, request='')",
    'read_tools': '(tools, write_names)',
    'redact': '(text)',
    'render_docs': '(registry=None)',
    'surface_fixed': "(spec, fixed=None, trigger='mcp')",
    'token_fields': 'tuple',
    'tool_kind': '(spec)',
}


def test_api_version():
    assert api.API_VERSION == (1, 1)


def test_the_api_has_the_frozen_names_and_shapes():
    assert {n: shape(getattr(api, n)) for n in api.__all__} == API
    assert {n: shape(getattr(host, n)) for n in host.__all__} == HOST
    assert api.PROVISIONAL <= set(api.__all__)


def test_the_api_is_cheap_to_import():
    """A manifest imports bookbot.api, and discovery may import a manifest: no Beancount, Fava or MCP."""
    code = ("import sys, bookbot.api; "
            "print(*[m in sys.modules for m in ('beancount', 'fava', 'mcp', 'bookbot.checks', 'bookbot.connectors')])")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["False"] * 5


def test_an_unknown_name_is_an_attribute_error():
    with pytest.raises(AttributeError, match="has no 'not_a_name'"):
        api.not_a_name  # noqa: B018
    assert "op" in dir(api)


def test_a_deprecated_name_warns(monkeypatch):
    monkeypatch.setitem(api._NAMES, "old_run", "bookbot.ops:run")
    monkeypatch.setitem(api.DEPRECATED, "old_run", "use run")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert api.old_run is api.run
    assert caught and issubclass(caught[0].category, DeprecationWarning) and "use run" in str(caught[0].message)
