# The host kit: a repo with its own server or engine (0.5)

Most repos use `bookbot mcp serve`, the Fava page and bookbot's runner. Some repos run bookbot from their own code:
an MCP server with more tools than the operations, or an ingestion engine of their own (`engine: external` in
`sources.yaml`). This page is for that code. It names the parts of bookbot that such code may import.

Import them from `bookbot.api.host` only. Every other module of bookbot is internal and can change in any version.
The names follow the rules of `bookbot.api` (one `API_VERSION`, see `plugins.md`). The names on this page came in API
1.1.

```python
from bookbot.api.host import mcp_operations, tool_kind
```

## The tool table of your MCP server

A repo server that keeps its own table of tools (a good safety check: each new tool is named by hand) must build it
from the operations that may be tools. A new version of bookbot can add operations: 0.5 adds `plugins.list`,
`plugins.doctor` and the operations of the simplefin plugin.

- `mcp_operations(root, *, hidden=(), read_only=False)`: the operations of the catalog of the repo at `root` that
  are on the mcp surface (`Op.on("mcp")`), less the names in `hidden`, less the writes when `read_only`, in name
  order. An operation for the command line only, and an operation of a plugin whose grant in `books.yaml` leaves
  `mcp` out, are never in the list. `registry=` uses that registry in place of the catalog.
- `tool_kind(spec)`: `"confirm"` for an operation that writes, `"read"` for one that does not. A write must be a
  confirming tool (`attach` or `confirming_tool` make one).

```python
TOOL_KINDS = {"whoami": "read", "commit_entries": "confirm", ...}  # your own tools, by hand

def check_table():
    ops = {s.tool_name: tool_kind(s) for s in mcp_operations(ROOT, hidden=MCP_HIDDEN)}
    missing = set(ops) - set(TOOL_KINDS)
    if missing or any(TOOL_KINDS[n] != k for n, k in ops.items() if n in TOOL_KINDS):
        raise RuntimeError(f"new or changed tools: {sorted(missing)}. Add them to TOOL_KINDS.")
```

Do not filter with `not spec.cli_only`. `cli_only` is true only for an operation on the command line alone; an
operation on `cli` and `api` (such as `plugins.doctor`) is not cli_only and is still not a tool.
