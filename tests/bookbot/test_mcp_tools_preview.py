"""The question shows a dry run in plain words first: its summary, then the new lines, then the result."""

from bookbot.mcp.tools import NEW_LINES, PREVIEW, preview_text


def test_the_summary_and_the_new_lines_come_first():
    result = {"ok": True, "summary": "Dry run: card would add 2 lines.",
              "previews": [{"step": "card", "new_lines": '2026-12-02 * "BEAN CART"\n  Expenses:Coffee  5.00 USD'}],
              "plan": ["x" * 2000]}
    text = preview_text(result)
    assert text.startswith("Summary: Dry run: card would add 2 lines.")
    assert text.index("New lines:") < text.index("Result: ") and "BEAN CART" in text
    assert text == preview_text(result)  # The same result, the same text.
    assert len(text) < 200 + NEW_LINES + PREVIEW


def test_a_result_with_no_summary_is_the_json_as_before():
    assert preview_text({"ok": True, "n": 1}) == '{"n": 1, "ok": true}'


def test_long_new_lines_are_cut():
    text = preview_text({"summary": "s", "previews": [{"new_lines": "y" * (NEW_LINES + 500)}]})
    assert "y" * NEW_LINES + "\n..." in text
