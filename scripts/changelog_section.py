"""Print the part of CHANGELOG.md for one version: the release notes of that version.

    python3 scripts/changelog_section.py 0.4.0 [CHANGELOG.md]

A part starts at a line `## <version>` (for example `## 0.4.0 (2026-12-07)`) and stops before the next `## ` line.
The heading line is not printed. Exit 1 if the file has no part for the version, or if the part is empty.

The lines of a paragraph or a list item are joined into one line. GitHub shows each line break of a release text as
a break, so the 120-column lines of CHANGELOG.md would look broken there. Fenced code stays as it is.
Standard library only: the release workflow runs it before it installs anything.
"""

from __future__ import annotations

import sys
from pathlib import Path


def section(text: str, version: str) -> str | None:
    """Return the body of the part for `version`, or None if the text has no such part."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if not line.startswith("## "):
            continue
        if start is not None:
            return "\n".join(lines[start:i]).strip()
        words = line[3:].split()
        if words and words[0] == version:
            start = i + 1
    if start is None:
        return None
    return "\n".join(lines[start:]).strip()


BLOCK_STARTS = ("- ", "* ", "+ ", "#", ">", "|", "```")


def unwrap(text: str) -> str:
    """Join the wrapped lines of each paragraph and list item. Keep blank lines, block starts and fenced code."""
    out: list[str] = []
    fenced = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            out.append(line)
            continue
        numbered = stripped.split(" ", 1)[0].rstrip(".").isdigit()  # "1. " starts an item of a numbered list.
        starts_block = not stripped or stripped.startswith(BLOCK_STARTS) or numbered
        if fenced or starts_block or not out or not out[-1].strip() or out[-1].lstrip().startswith(("#", "```")):
            out.append(line)
        else:
            out[-1] = out[-1].rstrip() + " " + stripped
    return "\n".join(out)


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print("usage: changelog_section.py VERSION [CHANGELOG.md]", file=sys.stderr)
        return 2
    version = argv[1]
    path = Path(argv[2] if len(argv) == 3 else "CHANGELOG.md")
    body = section(path.read_text(encoding="utf-8"), version)
    if not body:
        print(f"{path} has no part for version {version}", file=sys.stderr)
        return 1
    print(unwrap(body))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
