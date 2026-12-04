"""audit.commits: only a good signature keeps a commit out of the audit. A signature header alone does not."""

import datetime as dt

import pytest
from pydantic import ValidationError

from bookbot.ops import OpError
from bookbot.pipeline import audit
from bookbot.pipeline.sources import Pipeline

SEP = "\x1f"
STATUSES = "GNBXYREU"


@pytest.fixture
def fake_git(monkeypatch):
    """One commit for each signature status of git. Each one changed a path outside the allowlist."""

    def git(root, *args):
        if args[0] == "log":
            return "\n".join(SEP.join([f"{s.lower() * 12}", s, "someone", "someone@example.org", "2030-01-02", f"sig {s}"])
                             for s in STATUSES)
        return "src/code.py\n"

    monkeypatch.setattr(audit, "_git", git)


def audited(trust=()):
    out = audit.audit_commits("/repo", lambda path: False, today=dt.date(2030, 1, 3), trust=trust)
    assert out.commits == len(out.violations)
    return "".join(sorted(v.subject[-1] for v in out.violations))


def test_only_a_good_signature_is_not_audited(fake_git):
    assert audited() == "BENRUXY"


def test_a_repo_can_trust_e_and_u_and_nothing_else(fake_git):
    assert audited(["E"]) == "BNRUXY"
    assert audited(["U"]) == "BENRXY"
    assert audited(["E", "U"]) == "BNRXY"
    for status in "BXYRN":
        with pytest.raises(OpError, match="E and U only"):
            audited([status])


def test_the_setting_is_in_the_sources_file():
    assert Pipeline.model_validate({}).pipeline.audit_trust == []
    assert Pipeline.model_validate({"pipeline": {"audit_trust": ["E", "U"]}}).pipeline.audit_trust == ["E", "U"]
    with pytest.raises(ValidationError):
        Pipeline.model_validate({"pipeline": {"audit_trust": ["B"]}})


def test_the_operation_reads_the_setting(fake_git, tmp_path):
    from bookbot import ops

    (tmp_path / "books.yaml").write_text("books: {}\n")
    (tmp_path / "sources.yaml").write_text("pipeline:\n  audit_trust: [E]\n")
    out = ops.run("audit.commits", {"root": str(tmp_path)})
    assert sorted(v["subject"][-1] for v in out["violations"]) == list("BNRUXY")
    (tmp_path / "sources.yaml").write_text("pipeline: {}\n")
    assert len(ops.run("audit.commits", {"root": str(tmp_path)})["violations"]) == 7


def test_an_author_filter_audits_each_status(fake_git):
    out = audit.audit_commits("/repo", lambda path: False, authors=["someone"], today=dt.date(2030, 1, 3), trust=["E"])
    assert out.commits == len(STATUSES)
