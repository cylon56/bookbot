"""Rebuild the starter dashboards: bookbot/starter/dashboards/dashboards.tsx from its sources in src/.

  python -m bookbot.starter.build_dashboards           write the bundle
  python -m bookbot.starter.build_dashboards --check   write nothing; exit 1 when the bundle differs from its sources

For the maintainers of bookbot only. It needs Node and npx (bookbot.dashboards.build). The users of bookbot never
run it: `bookbot init` copies the bundle into the book, and a user edits that copy, or the sources and then
`python -m bookbot.dashboards.build` (see docs/dashboards.md).

The last line of the header is a stamp: the version of bookbot and a hash of the body (bookbot.dashboards.build). So a
change of `__version__` needs a new build too. The stamp says which bundles nobody edited: `bookbot fava --household`
replaces only those (bookbot.dashboards.custom, upgrade_pages).
"""

import argparse
import sys
from pathlib import Path

from bookbot.dashboards import build

ROOT = Path(__file__).resolve().parent / "dashboards"
SOURCES = ROOT / "src"
BUNDLE = ROOT / "dashboards.tsx"
HEADER = ("// The starter dashboards of bookbot, for fava-dashboards 2.x (one file: fava-dashboards reads no other).\n"
          "// bookbot init wrote this file. It is yours: edit it, or edit the sources and build again (see\n"
          "// docs/dashboards.md of bookbot). Built from {entry} of bookbot and the files it imports.\n"
          "// While nobody edits it, `bookbot fava --household` replaces it with the pages of a newer bookbot. The\n"
          "// next line tells that: the version, and a hash of all that follows it.\n"
          "{stamp}\n")


def options() -> dict:
    """The arguments of build() for the starter bundle. The test of the bundle uses the same ones."""
    return {"kit": SOURCES / "kit", "root": ROOT, "header": HEADER}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bookbot.starter.build_dashboards", allow_abbrev=False,
                                     description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 when the bundle is out of date")
    args = parser.parse_args(argv)
    try:
        if args.check:
            if build.differs(SOURCES / "pages", BUNDLE, **options()):
                print(f"Out of date: {BUNDLE}. Run python -m bookbot.starter.build_dashboards.", file=sys.stderr)
                return 1
            print(f"{BUNDLE} agrees with its sources.")
            return 0
        path = build.build(SOURCES / "pages", BUNDLE, **options())
        print(f"Wrote {path} ({len(path.read_text(encoding='utf-8').splitlines())} lines)")
        return 0
    except (RuntimeError, FileNotFoundError) as exc:
        print(f"Build failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
