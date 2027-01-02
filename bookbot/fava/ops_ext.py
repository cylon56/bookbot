"""Fava extension: the bookbot operations as an HTTP API and as buttons in the interface.

Load it in a book:  2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"

Endpoints (for example http://127.0.0.1:5000/<book>/extension/BookbotOps/...):
  GET  operations   Each operation on the api surface as JSON: name, help, input schema, and its button label if it
                    has one. Also `plugins` (the state of each plugin) and `problems` (one line per failed plugin).
  GET  ui_config    UI preferences from books.yaml `fava` (currently `compact_sidebar`, default true).
  POST run          Body {"name": ..., "input": {...}, "confirm": "..."}. Returns the same JSON as the CLI and MCP.
The page "Bookbot" in the sidebar shows a button for each operation that has a `ui` label.

Guards: the local-only checks of bookbot.fava.guard on every request (Host, no proxy header, and for POST a JSON body
with `Content-Type: application/json`, same-origin). The page script sends its requests through Fava's ctx.api, so
the URLs are right under `fava --prefix` too. A real write needs the confirmation word of the operation (bookbot.ops.call). The
repo is the folder with books.yaml at or above the folder of the book's main file. A request cannot set `root` or
`trigger`.

Writes are off by default. Fava has no login: each process that reaches the port can read the confirmation words
(GET operations) and send them. So a real write runs only when books.yaml has `fava: {writes: true}`. The env
variable BOOKBOT_FAVA_WRITES=0 turns the writes off for one process, whatever books.yaml says. With writes off, a
dry run still works, and the operations list shows no confirmation word. See SECURITY.md.

Each ledger has the operations of its own repo (bookbot.plugins.current(root)): two ledgers of two repos in one Fava
process do not share plugins or grants. A plugin that fails to load is a note on the page; the other operations work.

A bad or missing books.yaml must not stop Fava: an error in after_load_file makes each page of Fava fail. The
extension keeps the error, shows it on the Bookbot page, and `operations` and `run` answer it (HTTP 500), while
`ui_config` answers HTTP 200 with the default `compact_sidebar: true` so other Fava pages do not log errors. Fix the
file; the next load of the book (Fava reloads when a file of the book changes, or restart Fava) tries again.
"""

import os
from pathlib import Path

from fava.ext import FavaExtensionBase, extension_endpoint
from flask import jsonify, request

from bookbot import ops, plugins
from bookbot.catalog import load_operations
from bookbot.config import find_root, load_books
from bookbot.fava import guard

WRITES_ENV = "BOOKBOT_FAVA_WRITES"  # 0: no real write on this surface, whatever books.yaml says.
WRITES_OFF = ("Writes are off on the Fava surface. To turn them on, set `fava: {writes: true}` in books.yaml "
              f"(and do not set {WRITES_ENV}=0). A dry run works without it.")


class BookbotOps(FavaExtensionBase):
    """The bookbot operations, as an API and as buttons."""

    report_title = "Bookbot"
    has_js_module = True

    load_error = ""  # Why the operations did not load (a bad books.yaml). Empty: they loaded.
    load_problems: list[str] = []  # Plugins (and repo modules) that did not load. The other operations work.
    catalog: plugins.Catalog | None = None  # The operations of the repo of this ledger: one catalog per ledger.

    def after_load_file(self) -> None:
        try:
            root = self._root()
            load_operations(root)  # Also the global registry, for code that calls ops.run() with no registry.
            self.catalog = plugins.current(root)
        except Exception as e:  # noqa: BLE001  Any error here would make each page of Fava fail.
            self.load_error = f"bookbot could not load: {type(e).__name__}: {e}"
            self.load_problems, self.catalog = [], None
        else:
            self.load_error, self.load_problems = "", self.catalog.lines()

    def _registry(self) -> dict[str, ops.Op]:
        return self.catalog.registry if self.catalog else {}

    def _failed(self):
        return jsonify({"ok": False, "error": self.load_error}), 500

    def _root(self) -> str:
        return str(find_root(Path(self.ledger.beancount_file_path).parent))

    def writes_on(self) -> bool:
        """True when this surface may run a real write: books.yaml allows it and the env variable does not forbid it."""
        return os.environ.get(WRITES_ENV) != "0" and load_books(self._root()).fava.writes

    def compact_sidebar_on(self) -> bool:
        """True when Fava collapses its sidebar into its drawer at <=1100px (`books.yaml` `fava.compact_sidebar`)."""
        if self.load_error:
            return True
        try:
            return load_books(self._root()).fava.compact_sidebar
        except Exception:  # noqa: BLE001
            return True

    @extension_endpoint
    def ui_config(self):
        why = guard.check(request, post=False)
        if why:
            return jsonify({"ok": False, "error": why}), 403
        return jsonify({"ok": True, "compact_sidebar": self.compact_sidebar_on()})

    @extension_endpoint
    def operations(self):
        why = guard.check(request, post=False)
        if why:
            return jsonify({"ok": False, "error": why}), 403
        if self.load_error:
            return self._failed()
        reg = self._registry()
        rows = [r for r in ops.describe(reg) if reg[r["name"]].on("api")]
        # The fields that a run must have (task.run: name). The page draws a text box for each, so a button never
        # sends an empty input that fails with "name: Field required".
        rows = [{**row, "required": list(row["input"].get("required") or [])} for row in rows]
        writes = self.writes_on()
        if not writes:  # No word to read when no write can run.
            rows = [{**row, "confirm": ""} for row in rows]
        states = [{"name": s.name, "status": s.status, "version": s.version, "errors": s.errors}
                  for s in self.catalog.states.values()] if self.catalog else []
        return jsonify({"ok": True, "writes": writes, "operations": rows, "problems": self.load_problems,
                        "plugins": states})

    @extension_endpoint(methods=["POST"])  # type: ignore[arg-type]  # fava types the decorator as a union.
    def run(self):
        why = guard.check(request, post=True)
        if why:
            return jsonify({"ok": False, "error": why}), 403
        if self.load_error:
            return self._failed()
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"ok": False, "error": "the body must be one JSON object"}), 400
        given = body.get("input")
        if given is not None and not isinstance(given, dict):  # Missing or null: no input.
            return jsonify({"ok": False, "error": "`input` must be one JSON object (or left out)"}), 400
        name, data = str(body.get("name", "")), dict(given or {})
        reg = self._registry()
        spec = reg.get(name)
        if spec is not None and "root" in spec.input.model_fields:
            data["root"] = self._root()  # Always the repo of this book. A request cannot name another folder.
        surface = "ui" if body.get("surface") == "ui" else "api"
        if spec is not None and "trigger" in spec.input.model_fields:
            # Who started it, for the run log. A request cannot name another trigger: the `triggers` of a step
            # keep it for some surfaces.
            data["trigger"] = "button" if surface == "ui" else "api"
        if spec is not None and spec.writes and data.get("dry_run", True) is not True and not self.writes_on():
            return jsonify({"ok": False, "error": WRITES_OFF}), 403
        try:
            out = ops.call(name, data, surface=surface, confirm=str(body.get("confirm", "")), registry=reg)
        except ops.OpError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify(out)
