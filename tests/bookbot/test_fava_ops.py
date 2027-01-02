"""The Fava extension gives the bookbot operations as an API and as a page. Same result as the CLI."""


from pathlib import Path

import pytest
from fava.application import create_app
from flask.testing import Client

from bookbot import builtin, checks, ops  # noqa: F401
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"  # The shared fixtures of the tests.
FIXTURE = FIXTURES / "bookbot_repo"
BASE = "/biz/extension/BookbotOps"
LOCAL = {"Host": "127.0.0.1:5000"}
POST = LOCAL  # The page sends JSON through ctx.api: `json=` sets Content-Type: application/json.


@pytest.fixture
def client(tmp_path):
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    with (repo / "books.yaml").open("a") as f:  # Writes are off on this surface by default (test_security_fava.py).
        f.write("\nfava:\n  writes: true\n")
    main = repo / "biz" / "main.beancount"
    main.write_text(main.read_text() + '\n2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"\n')
    app = create_app([str(main)])
    app.testing = True
    slug = next(iter(app.config["LEDGERS"].ledgers_by_slug)) if hasattr(app.config.get("LEDGERS"), "ledgers_by_slug") else None
    c = app.test_client()
    c.base = f"/{slug}/extension/BookbotOps" if slug else BASE
    c.repo = repo
    return c


def test_operations_lists_each_operation_with_its_schema(client):
    r = client.get(f"{client.base}/operations", headers=LOCAL)
    assert r.status_code == 200
    rows = {o["name"]: o for o in r.get_json()["operations"]}
    assert rows["check.all"]["ui"] == "Run all checks" and "properties" in rows["check.all"]["input"]


def test_operations_lists_the_required_fields_so_the_page_can_ask_for_them(client):
    """task.run needs `name`: the page draws a box for it (BookbotOps.js). Before, its button sent no name and each
    click failed with "name: Field required"."""
    from bookbot import tasks  # noqa: F401  (task.run)

    rows = {o["name"]: o for o in client.get(f"{client.base}/operations", headers=LOCAL).get_json()["operations"]}
    assert rows["task.run"]["ui"] == "Run task" and rows["task.run"]["required"] == ["name"]
    assert rows["check.all"]["required"] == []
    assert all(set(o["required"]) <= set(o["input"].get("properties", {})) for o in rows.values())


def test_run_gives_the_same_result_as_the_cli_path(client):
    r = client.post(f"{client.base}/run", headers=POST, json={"name": "check.all", "input": {"commands": False}})
    assert r.status_code == 200

    def timeless(out):  # The time and the seconds of a run are its own.
        return {**{k: v for k, v in out.items() if k not in ("at", "seconds")},
                "results": [{k: v for k, v in x.items() if k != "seconds"} for x in out["results"]]}

    assert timeless(r.get_json()) == timeless(ops.run("check.all", {"commands": False, "root": str(client.repo)}))
    assert r.get_json()["at"] and r.get_json()["bookbot_version"]
    assert r.get_json()["ok"] is True and {x["book"] for x in r.get_json()["results"]} == {"biz", "home"}


def test_run_from_the_interface_surface(client):
    r = client.post(f"{client.base}/run", headers=POST, json={"name": "check.all", "surface": "ui",
                                                               "input": {"commands": False}})
    assert r.status_code == 200 and r.get_json()["ok"] is True


def test_requests_from_another_site_are_refused(client):
    assert client.get(f"{client.base}/operations", headers={"Host": "evil.example"}).status_code == 403
    body = {"name": "check.all", "input": {"commands": False}}
    # A form or text/plain POST needs no preflight, so a page of another site can send it. It is refused.
    plain = client.post(f"{client.base}/run", headers={**LOCAL, "Content-Type": "text/plain"}, data='{"name": "check.all"}')
    assert plain.status_code == 403 and "JSON" in plain.get_json()["error"]
    form = client.post(f"{client.base}/run", headers={**LOCAL, "X-Bookbot": "run"}, data={"name": "check.all"})
    assert form.status_code == 403
    cross = {**POST, "Origin": "http://evil.example"}
    assert client.post(f"{client.base}/run", headers=cross, json=body).status_code == 403


def test_a_bad_request_is_a_400_with_a_message(client):
    r = client.post(f"{client.base}/run", headers=POST, json={"name": "nope"})
    assert r.status_code == 400 and "no operation" in r.get_json()["error"]


def test_the_page_and_its_script_are_served(client):
    page = client.get(f"{client.base}/", headers=LOCAL)
    assert page.status_code == 200 and b'id="bookbot-result" role="status" aria-live="polite"' in page.data and b"bookbot-write" in page.data
    script = client.get(client.base.replace("/extension/", "/extension_js_module/") + ".js", headers=LOCAL)
    assert script.status_code == 200 and b"onExtensionPageLoad" in script.data


def test_a_write_operation_needs_the_word_over_the_api(client):
    (client.repo / "sources.yaml").write_text(
        "pipeline:\n  command: [sh, -c, 'echo {trigger} > ran.txt']\nsteps:\n  - {id: a, run: [x]}\n")
    run = {"name": "pipeline.run"}
    dry = client.post(f"{client.base}/run", headers=POST, json=run)
    assert dry.status_code == 200 and dry.get_json()["started"] is False and dry.get_json()["plan"]["due"]
    refused = client.post(f"{client.base}/run", headers=POST, json={**run, "input": {"dry_run": False}})
    assert refused.status_code == 400 and "REFRESH" in refused.get_json()["error"]
    assert not (client.repo / "ran.txt").exists()
    real = client.post(f"{client.base}/run", headers=POST,
                       json={**run, "input": {"dry_run": False, "trigger": "button"}, "confirm": "REFRESH", "surface": "ui"})
    assert real.status_code == 200 and real.get_json()["started"] is True
    import time
    for _ in range(200):
        if (client.repo / "ran.txt").exists():
            break
        time.sleep(0.1)
    assert (client.repo / "ran.txt").read_text().strip() == "button"


def test_the_endpoints_work_under_a_url_prefix(client):
    """`fava --prefix /books` mounts the app under /books (the CLI sets SCRIPT_NAME with a dispatcher, as here). The
    page script uses ctx.api, which knows the prefix (test_fava_page_js.py). Here: the endpoints answer under it."""
    app, inner = client.application, client.application.wsgi_app

    def prefixed(environ, start_response):
        path = environ["PATH_INFO"]
        if not path.startswith("/books/"):
            start_response("404 NOT FOUND", [("Content-Type", "text/plain")])
            return [b"not found"]
        environ["SCRIPT_NAME"], environ["PATH_INFO"] = "/books", path[len("/books"):]
        return inner(environ, start_response)

    app.wsgi_app = prefixed
    c = app.test_client()
    assert c.get(f"{client.base}/operations", headers=LOCAL).status_code == 404  # Not under the prefix.
    r = c.get(f"/books{client.base}/operations", headers=LOCAL)
    assert r.status_code == 200 and r.get_json()["ok"] is True
    ui = c.get(f"/books{client.base}/ui_config", headers=LOCAL)
    assert ui.status_code == 200 and ui.get_json() == {"ok": True, "compact_sidebar": True}
    r = c.post(f"/books{client.base}/run", headers=LOCAL, json={"name": "check.all", "input": {"commands": False}})
    assert r.status_code == 200 and r.get_json()["ok"] is True


def test_a_body_that_is_not_a_json_object_is_a_400(client):
    r = client.post(f"{client.base}/run", headers=LOCAL, data="[1, 2]", content_type="application/json")
    assert r.status_code == 400 and "JSON object" in r.get_json()["error"]


@pytest.mark.parametrize("bad", ["    unknown_key: 1\n", "books: [\n", None])
def test_a_bad_or_missing_books_yaml_does_not_take_fava_down(tmp_path, bad):
    """An error in the after_load_file hook of an extension makes each page of Fava fail (HTTP 500). The extension
    keeps the error and shows it on the Bookbot page and in the endpoints. The other pages of Fava work."""
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    if bad is None:
        (repo / "books.yaml").unlink()
        (repo / ".git").mkdir(exist_ok=True)  # The search for books.yaml stops here.
    else:
        with (repo / "books.yaml").open("a") as f:
            f.write(bad)
    main = repo / "biz" / "main.beancount"
    main.write_text(main.read_text() + '\n2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"\n')
    app = create_app([str(main)])
    app.testing = True
    c = app.test_client()
    slug = next(iter(app.config["LEDGERS"].ledgers_by_slug))
    assert c.get(f"/{slug}/income_statement/", headers=LOCAL).status_code == 200
    page = c.get(f"/{slug}/extension/BookbotOps/", headers=LOCAL)
    assert page.status_code == 200 and b"bookbot could not load" in page.data
    r = c.get(f"/{slug}/extension/BookbotOps/operations", headers=LOCAL)
    assert r.status_code == 500 and r.get_json()["error"].startswith("bookbot could not load")
    assert "books.yaml" in r.get_json()["error"]  # The error names the file (ConfigError, or no books.yaml).
    ui = c.get(f"/{slug}/extension/BookbotOps/ui_config", headers=LOCAL)
    assert ui.status_code == 200 and ui.get_json() == {"ok": True, "compact_sidebar": True}
    r = c.post(f"/{slug}/extension/BookbotOps/run", headers=LOCAL, json={"name": "books.list"})
    assert r.status_code == 500 and r.get_json()["ok"] is False


@pytest.mark.parametrize("name", ["books.list", "snapshot.check"])
def test_an_operation_reads_the_repo_of_the_book_not_the_folder_of_fava(client, tmp_path, monkeypatch, name):
    """Fava can start in any folder. Each operation must use the repo of the book (the endpoint fixes `root`)."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / ".git").mkdir()  # The search for books.yaml stops here: no books.yaml in this folder.
    monkeypatch.chdir(elsewhere)
    r = client.post(f"{client.base}/run", headers=POST, json={"name": name})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["ok"] is True
    assert r.get_json() == ops.run(name, {"root": str(client.repo)})


def test_a_repo_module_that_does_not_load_leaves_the_other_operations(tmp_path):
    """A module of books.yaml `operations` that fails to import is a note on the page; core operations still run."""
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    with (repo / "books.yaml").open("a") as f:
        f.write("\noperations: [bbt_fava_broken]\n")
    (repo / "bbt_fava_broken.py").write_text("import no_such_module_xyz\n")
    main = repo / "biz" / "main.beancount"
    main.write_text(main.read_text() + '\n2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"\n')
    app = create_app([str(main)])
    app.testing = True
    c = app.test_client()
    slug = next(iter(app.config["LEDGERS"].ledgers_by_slug))
    page = c.get(f"/{slug}/extension/BookbotOps/", headers=LOCAL)
    assert page.status_code == 200 and b"bbt_fava_broken" in page.data
    r = c.get(f"/{slug}/extension/BookbotOps/operations", headers=LOCAL)
    assert r.status_code == 200 and "no_such_module_xyz" in r.get_json()["problems"][0]
    r = c.post(f"/{slug}/extension/BookbotOps/run", headers=LOCAL, json={"name": "books.list"})
    assert r.status_code == 200 and r.get_json()["ok"] is True


@pytest.mark.parametrize("given", ["abc", "", 5, 0, True, False, [], [1], ["ab"], [["commands", False]]])
def test_an_input_that_is_not_an_object_is_a_json_error_400(client, given):
    r = client.post(f"{client.base}/run", headers=POST, json={"name": "books.list", "input": given})
    assert r.status_code == 400 and r.get_json()["ok"] is False and "JSON object" in r.get_json()["error"]


@pytest.mark.parametrize("body", [{}, {"input": None}, {"input": {}}])
def test_a_missing_or_null_input_is_an_empty_one(client, body):
    r = client.post(f"{client.base}/run", headers=POST, json={"name": "books.list", **body})
    assert r.status_code == 200 and "error" not in r.get_json()


def test_the_page_runs_nothing_in_the_household_server(client):
    """The Bookbot page of Fava has buttons that write with `fava: {writes: true}`. The wall lets none of them by."""
    from bookbot.fava import household_wsgi

    for mode in household_wsgi.MODES:
        app = household_wsgi.make_app(client.repo, "biz", 5077, mode)
        base = f"/{app.slug()}/extension/BookbotOps"
        body = {"name": "check.all", "input": {"commands": False}}
        second = app.fava.test_client().post(f"{base}/run", headers={"Host": "127.0.0.1"}, json=body)
        assert second.status_code == 401  # The second wall: Fava is read-only itself.
        web, local = Client(app), {"Host": "127.0.0.1:5077"}
        assert web.get(f"{base}/operations", headers=local).status_code == 200
        ui = web.get(f"{base}/ui_config", headers=local)
        assert ui.status_code == 200 and ui.get_json() == {"ok": True, "compact_sidebar": True}
        assert web.post(f"{base}/run", headers=local, json=body).status_code == 403


def test_fava_compact_sidebar_config_validation(tmp_path):
    from bookbot import config

    assert config.FavaConfig().compact_sidebar is True
    assert config.FavaConfig(compact_sidebar=False).compact_sidebar is False
    assert config.FavaConfig(compact_sidebar=True).compact_sidebar is True

    for label, extra in (
        ("unknown", "\nfava:\n  nope: true\n"),
        ("bad_type", "\nfava:\n  compact_sidebar: [1]\n"),
        ("int_zero", "\nfava:\n  compact_sidebar: 0\n"),
        ("int_one", "\nfava:\n  compact_sidebar: 1\n"),
        ("str_false", '\nfava:\n  compact_sidebar: "false"\n'),
        ("str_true", '\nfava:\n  compact_sidebar: "true"\n'),
    ):
        repo = copy_repo(FIXTURE, tmp_path / label)
        with (repo / "books.yaml").open("a", encoding="utf-8") as f:
            f.write(extra)
        config._load.cache_clear()
        with pytest.raises(config.ConfigError):
            config.load_books(repo)


@pytest.mark.parametrize(("extra", "expected"), [
    ("", True),
    ("\nfava:\n  compact_sidebar: true\n", True),
    ("\nfava:\n  compact_sidebar: false\n", False),
])
def test_ui_config_endpoint_reflects_books_yaml(tmp_path, extra, expected):
    from bookbot import config

    repo = copy_repo(FIXTURE, tmp_path / f"repo-{expected}-{len(extra)}")
    if extra:
        with (repo / "books.yaml").open("a", encoding="utf-8") as f:
            f.write(extra)
    config._load.cache_clear()
    main = repo / "biz" / "main.beancount"
    main.write_text(main.read_text(encoding="utf-8") + '\n2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"\n',
                    encoding="utf-8")
    app = create_app([str(main)])
    app.testing = True
    slug = next(iter(app.config["LEDGERS"].ledgers_by_slug))
    r = app.test_client().get(f"/{slug}/extension/BookbotOps/ui_config", headers=LOCAL)
    assert r.status_code == 200 and r.get_json() == {"ok": True, "compact_sidebar": expected}
