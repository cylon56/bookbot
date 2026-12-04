"""`python -m bookbot <operation>` and the `bookbot` command."""

import json
import sys

from bookbot.catalog import load_operations
from bookbot.config import UntrustedRoot
from bookbot.ops import cli


def main() -> int:
    try:
        load_operations()
        return cli()
    except UntrustedRoot as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
