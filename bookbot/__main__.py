"""`python -m bookbot <operation>` and the `bookbot` command."""

import json
import sys

from bookbot.catalog import load_operations
from bookbot.config import ConfigError, UntrustedRoot
from bookbot.ops import cli


def main() -> int:
    """Run the command. A config problem (no books.yaml, a bad books.yaml, a books.yaml of another user) is one JSON
    line with `ok: false` and exit code 2, as an OpError is."""
    try:
        load_operations()
        return cli()
    except (UntrustedRoot, ConfigError, FileNotFoundError) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
