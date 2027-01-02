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
    'BookSet': 'model root owner mcp checks operations plugins tasks names fava hosting facts books',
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
    'PostingOptions': ('model book out pending pending_out balances balance_every_days accounts ignore_accounts rules '
                       'unmatched_out unmatched_in rotation_days timezone known_ids mappings extra_meta'),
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
    'Fetched': 'dataclass step snapshot path batch requests',
    'HELD_ENV': 'str',
    'KIND_KEY': 'str',
    'McpSettings': 'dataclass prefix tokens_path audit_db owner header',
    'NewLine': 'dataclass date account other amount currency id text',
    'Op': 'dataclass name fn input output writes help ui confirm surfaces plugin',
    'PLAN_ARG': 'str',
    'PROVISIONAL': 'frozenset',
    'Pipeline': 'model pipeline steps sources',
    'Preview': 'dataclass word text data note label headline',
    'QUESTION_TTL': 'float',
    'Questions': 'class',
    'RESOLVED_ARGS': 'tuple',
    'SecretError': 'class',
    'Step': 'model id name run connector options schedule timeout needs feeds writes windowed window secret profile triggers fed_by',
    'TIMED_OUT': 'int',
    'Token': 'dataclass id name expires_at role',
    'USER_INTERACTION_KEY': 'str',
    'alert_changes': '(entries, patterns=())',
    'alert_key': '(text, patterns=())',
    'alert_state': '(runs, labels=None, patterns=())',
    'args_digest': '(args)',
    'arguments': '(params, args, *, args_max=2000)',
    'as_tool': '(spec, registry=None, fixed=None)',
    'asking_tool': '(write=None, *, prepare, asker, context_type, name=None, description=None, args_max=2000)',
    'attach': '(server, registry=None, wrap=None, read_only=False, fixed=None, *, confirm=None, context_type=None, unconfirmed_writes=False)',
    'audit_commits': '(root, allowed, since_days=8, authors=None, today=None, trust=())',
    'audit_row': "(s, *, token_id, surface, tool, args, ok, error='', detail='', status='', protocol='', client='', path=None)",
    'audit_schema': 'str',
    'balance_failures': '(errors)',
    'call': "(name, data=None, *, surface='api', confirm='', registry=None)",
    'can_elicit': '(ctx)',
    'check_changes': '(book, root, changes, snapshot_file, skip=())',
    'cli': '(argv=None, registry=None)',
    'client_of': '(context)',
    'confirm_schema': '(word)',
    'confirm_word': "(years, book_word='BOOK', change_word='CHANGE {year}')",
    'confirming_tool': '(spec, confirm, context_type, registry=None, defaults=None, fixed=None)',
    'connect_audit': '(s, path=None)',
    'current_catalog': '(root=None, reload=False)',
    'describe': '(registry=None, ui_only=False)',
    'digest': '(data)',
    'fava_guard': "(req, post, header='', value='')",
    'fetch_step': '(root, step_id, *, days=None, now=None, raw=None, connector=None, resolve=None)',
    'input_date': '(spec, today, root)',
    'join_alerts': '(alerts)',
    'last_good_runs': '(log, kept_only=True)',
    'last_json': '(out)',
    'late_line_alert': '(item)',
    'late_line_causes': "(late, failed, step='')",
    'late_lines': '(entries, lines)',
    'list_tokens': '(s, path=None)',
    'load_catalog': '(root=None)',
    'load_operations': '(root=None)',
    'load_pipeline': '(path)',
    'load_tokens': '(s, path=None)',
    'load_uncached': '(path)',
    'log_entries': '(log)',
    'mcp_operations': '(root=None, *, hidden=(), read_only=False, registry=None)',
    'mcp_settings': ("(books, env_tokens=None, env_db=None, header='# Tokens for the MCP server.\\n# One record per "
                     "token. secret_sha256 is the sha256 of the secret. This file never holds a secret.\\n')"),
    'migrate_tokens': '(s, db, path=None)',
    'mint_token': '(s, name, days=90, path=None, role=None)',
    'name_late_lines': '(steps, results)',
    'names_of': '(root)',
    'operations': '(registry=None)',
    'overlay': '(root, changes, skip=())',
    'plan_steps': '(pipeline, last_good, today, only=None, everything=False, trigger=None)',
    'question': "(name, doc, shown, preview, key_digest, request='')",
    'read_tools': '(tools, write_names)',
    'redact': '(text)',
    'render_docs': '(registry=None)',
    'resolve_secret': "(ref, *, hint='', env=None)",
    'revoke_token': '(s, token_id, path=None)',
    'run_alerts': '(meta)',
    'save_tokens': '(s, rows, path=None)',
    'sh': '(cmd, cwd, timeout=120, strip=True, group=False, env=None, kill_wait=5)',
    'sorted_runs': '(entries)',
    'source_status': '(pipeline, root, today)',
    'stageable_files': '(paths, root)',
    'step_report': '(step, code, out, seconds)',
    'stop_group': '(proc, wait=5)',
    'surface_fixed': "(spec, fixed=None, trigger='mcp')",
    'token_fields': 'tuple',
    'tool_kind': '(spec)',
    'tracked_files': '(paths, root)',
    'trim_log': '(text, keep)',
    'verify_token': '(s, token, path=None, now=None)',
}


def test_api_version():
    assert api.API_VERSION == (1, 0)


def test_the_api_has_the_frozen_names_and_shapes():
    assert {n: shape(getattr(api, n)) for n in api.__all__} == API
    assert {n: shape(getattr(host, n)) for n in host.__all__} == HOST
    assert api.PROVISIONAL <= set(api.__all__)
    assert host.PROVISIONAL <= set(host.__all__)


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
