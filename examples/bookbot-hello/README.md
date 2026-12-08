# bookbot-hello

An example bookbot plugin. It adds two operations:

- `hello.greet` (reads): a greeting and the books of the repo.
- `hello.note` (writes): add a line to a notes file of the repo. A dry run by default.

Turn it on in `books.yaml`:

```yaml
plugins:
  hello:
    surfaces: [cli, api, ui]     # default [cli]. Add mcp to make its operations agent tools.
    config:
      greeting: Good morning
      notes_file: notes/hello.txt
```

Run its tests from this folder: `uv run --with-editable ../.. pytest`. docs/plugins.md of bookbot explains each file.
