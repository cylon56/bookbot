"""Beancount text helpers."""


def quote(s, *, apostrophe: bool = False, oneline: bool = False, backslash: bool = True) -> str:
    """Make a Beancount string literal.

    backslash: double each backslash.
    apostrophe: change each double quote to an apostrophe. Else escape it with a backslash.
    oneline: change each newline to a space.
    """
    s = str(s)
    if backslash:
        s = s.replace("\\", "\\\\")
    s = s.replace('"', "'" if apostrophe else '\\"')
    if oneline:
        s = s.replace("\n", " ")
    return '"' + s + '"'
