"""Audit the commits of the cloud runs: did a commit change a path that the commit allowlist does not name?

A repo with no branch rules on its main branch can read this audit instead, for example each week. It reads git
only: no fetch, no write. A move of the layout (for example a move of the ledgers to a new folder) shows up once,
as violations of that week: an old commit names the old paths, and this operation maps nothing and guesses nothing.

Which commits are audited, when no author is given. git gives each commit a signature status (`%G?`):
  G        a good signature of a key that this machine has. Not audited: it is a commit of a person.
  N        no signature. Audited.
  B X Y R  a bad signature, or a good one of an expired or revoked key. Always audited.
  E U      E: the signature cannot be checked (the key is not on this machine). U: a good signature of a key that
           this machine does not trust. Audited, unless sources.yaml `pipeline.audit_trust` names the status.
A signature header alone proves nothing: anybody can sign a commit with a key of their own, and on a machine
without that key the status is E. So a repo trusts E only when the machine of the audit cannot have the keys of
its people, and it knows the gap: there, a commit that carries any well-formed signature is not audited.
"""

import datetime as dt
import subprocess
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field

from bookbot import platform
from bookbot.ops import OpError, op
from bookbot.pipeline.ops import _load

MAX_VIOLATIONS = 20
MAX_PATHS = 10
_SEP = "\x1f"
GOOD = "G"  # A good signature of a known key: the only status that is never audited.
TRUSTABLE = ("E", "U")  # The statuses that a repo may trust (sources.yaml `pipeline.audit_trust`).


class AuditIn(BaseModel):
    since_days: int = Field(8, ge=1, le=400, description="audit the commits of the last N days")
    authors: list[str] = Field(
        default_factory=list,
        description="match a substring of the author name or email. Empty: audit the commits that have no good "
                    "signature (the cloud commits)")
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class Violation(BaseModel):
    commit: str
    author: str
    date: str
    subject: str
    paths: list[str]


class AuditOut(BaseModel):
    ok: bool
    commits: int
    violations: list[Violation]
    more_violations: int = 0
    note: str = ""  # A repo with no sources.yaml: there is no allowlist, so no commit is a violation.


def _git(root: Path, *args: str) -> str:
    try:
        r = subprocess.run([platform.git_command(root), "-C", str(root), *args], capture_output=True, text=True,
                           timeout=120, check=False, encoding="utf-8", errors="replace", **platform.headless_kwargs())
    except OSError as e:
        raise OpError(platform.git_not_started(e)) from None
    if r.returncode != 0:
        raise OpError(f"git {args[0]} failed: {r.stderr.strip()[:200]}")
    return r.stdout


def audit_commits(root: Path, allowed, since_days: int = 8, authors: list[str] | None = None,
                  today: dt.date | None = None, trust: Sequence[str] = ()) -> AuditOut:
    """The commits of the last since_days that match, and those that changed a path outside `allowed(path)`.
    trust: the signature statuses, of E and U, that are not audited (see the module text). Default: none."""
    unknown = sorted(set(trust) - set(TRUSTABLE))
    if unknown:
        raise OpError(f"audit trust can name {' and '.join(TRUSTABLE)} only, not {', '.join(unknown)}")
    skipped = {GOOD, *trust}
    since = (today or dt.date.today()) - dt.timedelta(days=since_days)
    log = _git(root, "log", f"--since={since.isoformat()}", f"--format=%H{_SEP}%G?{_SEP}%an{_SEP}%ae{_SEP}%cs{_SEP}%s")
    wanted = [a.lower() for a in authors or []]
    commits, bad = 0, []
    for line in log.splitlines():
        sha, sig, name, email, day, subject = (line.split(_SEP) + [""] * 6)[:6]
        if wanted:
            if not any(a in f"{name} {email}".lower() for a in wanted):
                continue
        elif sig in skipped:  # A commit with a good signature is a commit of a person. All others are audited.
            continue
        commits += 1
        names = [p for p in _git(root, "show", "--name-only", "--format=", sha).splitlines() if p]
        outside = [p for p in names if not allowed(p)]
        if outside:
            bad.append(Violation(commit=sha[:12], author=name, date=day, subject=subject[:100], paths=outside[:MAX_PATHS]))
    return AuditOut(ok=not bad, commits=commits, violations=bad[:MAX_VIOLATIONS],
                    more_violations=max(0, len(bad) - MAX_VIOLATIONS))


@op("audit.commits", AuditIn, AuditOut, ui="Audit commits")
def audit_commits_op(inp: AuditIn) -> AuditOut:
    """List the commits of the last days that changed a path outside the commit allowlist of sources.yaml. It reads
    git only. A repo with no sources.yaml has no pipeline and no allowlist: it counts the commits, and none is a
    violation."""
    from bookbot.config import find_root
    from bookbot.pipeline.sources import SOURCES_NAME

    folder = find_root(Path(inp.root) if inp.root else None)
    if not (folder / SOURCES_NAME).is_file():
        out = audit_commits(folder, lambda path: True, inp.since_days, inp.authors)
        return out.model_copy(update={"note": f"no {SOURCES_NAME} in this repo, so there is no commit allowlist: "
                                              f"{out.commits} commit(s) of the last {inp.since_days} days were "
                                              "counted, and none is a violation"})
    folder, pipeline = _load(inp.root)
    return audit_commits(folder, pipeline.allowed, inp.since_days, inp.authors, trust=pipeline.pipeline.audit_trust)
