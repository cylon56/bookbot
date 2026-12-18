"""The question shows a dry run in plain words: first what happens if the person types the word, then the counts,
then the new entries one line each, then the word, and last the details for checking (the tool and its arguments)."""

from bookbot.mcp.tools import NEW_ENTRIES, PREVIEW, Preview, dry_run_headline, first_sentence, preview_text, question

SUMMARY = ("Dry run: nothing changed. A real run would run card, then the checks, then commit if they pass. card (csv): "
           "would add 2 new lines to home/sync/csv/2026.beancount; 1 line waits for your decision (flag !); the "
           "checks pass on a copy with them.")
LINES = '''2026-12-02 * "Bean Cart" "BEAN CART 0042"
  import-id: "csv:Example Bank - Rewards Card/sha256:0123456789abcdef"
  rule: "category:Coffee Shops"
  Liabilities:Card:Example                        -5.00 USD
  Expenses:Coffee                                  5.00 USD

2026-12-04 ! "Dr. Lee" "DR LEE DENTAL"
  import-id: "csv:Example Bank - Rewards Card/sha256:fedcba9876543210"
  category: "Medical"
  Liabilities:Card:Example                       -80.00 USD
  Expenses:Uncategorized                          80.00 USD'''


def result(lines: str = LINES, new: int = 2, **more) -> dict:
    return {"ok": True, "summary": SUMMARY, "plan": {"due": [{"step": "card"}]}, "x": ["y" * 2000],
            "previews": [{"step": "card", "new": new, "new_lines": lines}], **more}


def form(res: dict, doc: str = "Run the pipeline now. More.") -> str:
    preview = Preview("REFRESH", preview_text(res), data=res, label="dry run", headline=dry_run_headline(res))
    return question("pipeline.execute", doc, '{"commit": true, "only": ["card"]}', preview, "0" * 16, "1a2b3c4d")


def test_the_form_says_first_what_the_word_does_then_the_counts_the_entries_and_the_arguments():
    text = form(result())
    assert text.splitlines()[0] == "If you type REFRESH, bookbot will run card, then the checks, then commit if they pass."
    assert "Dry run: nothing changed" not in text and "A real run would" not in text
    body = text.split("<<<\n")[1].split("\n>>>")[0]
    assert body == ("card (csv): would add 2 new lines to home/sync/csv/2026.beancount; 1 line waits for your decision "
                    "(flag !); the checks pass on a copy with them.\n\n"
                    "The new entries (2):\n"
                    "2026-12-02 Bean Cart: 5.00 USD, Liabilities:Card:Example to Expenses:Coffee\n"
                    "2026-12-04 ! Dr. Lee: 80.00 USD, Liabilities:Card:Example to Expenses:Uncategorized")
    # No import ids, no rule lines, no JSON of the result: the digest covers them.
    assert "import-id" not in text and "sha256" not in text and "yyyy" not in text and '"ok"' not in text
    assert text.split(">>>\n")[1] == (
        "\nType REFRESH to confirm. If you did not ask for this, decline.\n"
        "Press Escape or Cancel to change nothing — nothing changes unless you type REFRESH.\n\n"
        "Details, for checking:\n"
        'Tool: pipeline.execute. Arguments: {"commit": true, "only": ["card"]}\n'
        "Digest of the arguments and the dry run: 0000000000000000. Request 1a2b3c4d.")
    assert text == form(result())  # The same result, the same text.


def test_a_long_dry_run_shows_the_first_entries_and_how_many_more():
    many = "\n\n".join(LINES.split("\n\n")[0].replace("12-02", f"12-{d:02d}") for d in range(1, 29))
    text = form(result(many, new=28))
    assert f"The new entries (the first {NEW_ENTRIES} of 28):" in text and f"… {28 - NEW_ENTRIES} more" in text
    assert len(text.splitlines()) <= 30 and "2026-12-15 Bean Cart" in text and "2026-12-16" not in text
    # The pipeline cuts its new lines at 2500 characters: the entries that it cut count in "more".
    clipped = form(result(many[:2500] + f"\n... ({len(many) - 2500} more characters)", new=40))
    assert "The new entries (the first 9 of 40):" in clipped and "… 31 more" in clipped
    assert "more characters" not in clipped
    # Cut inside an entry: that entry is not shown, and it counts in "more".
    few = form(result(LINES[:-30] + "\n... (30 more characters)", new=2))
    assert "The new entries (the first 1 of 2):" in few and "… 1 more" in few and "Dr. Lee" not in few


def test_the_first_line_is_never_cut_inside_a_sentence():
    assert first_sentence("Run the pipeline now and wait for it: the steps. For a scheduler\nand more.") == (
        "Run the pipeline now and wait for it: the steps.")
    assert first_sentence("Append entries") == "Append entries."
    plain = question("commit_entries", "Append entries to the ledger and commit. Then more.", "none",
                     Preview("BOOK", "Add 1 line"), "0" * 16)
    assert plain.splitlines()[0] == "If you type BOOK, commit_entries runs: Append entries to the ledger and commit."
    assert question("x", "", "none", Preview("BOOK", "t"), "0" * 16).startswith("If you type BOOK, x runs.\n")


def test_a_summary_with_no_real_run_sentence_stays_in_the_marks():
    res = {"ok": True, "summary": "Dry run: nothing changed. No step is due: a real run would run none."}
    assert dry_run_headline(res) == "" and preview_text(res) == "No step is due: a real run would run none."


def test_a_result_with_no_summary_is_the_json_as_before():
    assert preview_text({"ok": True, "n": 1}) == '{"n": 1, "ok": true}'
    assert preview_text({"ok": True, "n": "z" * 2000}).endswith(" ...")
    assert len(preview_text({"ok": True, "n": "z" * 2000})) == PREVIEW + 4


def test_another_directive_shows_its_first_line():
    text = preview_text(result('2026-12-04 balance Liabilities:Card:Example  -55.35 USD\n  import-id: "x"', new=0))
    assert "2026-12-04 balance Liabilities:Card:Example -55.35 USD" in text


def test_plain_line_previews_follow_the_summary_one_line_each():
    from bookbot.mcp.tools import plain_lines

    res = {"ok": True, "summary": "Dry run: nothing changed. A real run would decide 2 waiting lines in a.beancount. "
                                  "The checks pass.", "previews": ["2026-10-12  SHOP  1.00 USD  -> Expenses:A",
                                                                    "x\ny", {"step": "s", "new": 0}]}
    assert dry_run_headline(res) == "bookbot will decide 2 waiting lines in a.beancount."
    assert preview_text(res) == "The checks pass.\n\n2026-10-12 SHOP 1.00 USD -> Expenses:A\nx y"
    many = plain_lines([f"line {n} " + "x" * 300 for n in range(NEW_ENTRIES + 3)])
    assert len(many) == NEW_ENTRIES + 3 and all(len(x) > 300 for x in many)  # Each one, whole: never "… N more".
