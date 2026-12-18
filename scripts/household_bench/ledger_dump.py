"""Print the transactions of a book as JSON, for the checks of the benchmark. Run it with the Python of bookbot:

    <env>/bin/python ledger_dump.py BOOKS_DIR [BALANCE_ACCOUNT BALANCE_DATE]

With an account and a date, it also prints the balance of the account at the end of that day.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

from beancount import loader
from beancount.core import data


def main() -> int:
    books = Path(sys.argv[1])
    entries, errors, _ = loader.load_file(str(books / "books/personal/main.beancount"))
    txns = []
    balance = Decimal(0)
    account, until = (sys.argv[2], dt.date.fromisoformat(sys.argv[3])) if len(sys.argv) > 3 else ("", None)
    for e in entries:
        if not isinstance(e, data.Transaction):
            continue
        txns.append({"date": e.date.isoformat(), "payee": e.payee or "", "narration": e.narration or "",
                     "flag": e.flag, "postings": [{"account": p.account, "amount": str(p.units.number)}
                                                  for p in e.postings if p.units is not None]})
        if until and e.date <= until:
            balance += sum((p.units.number for p in e.postings if p.account == account and p.units), Decimal(0))
    print(json.dumps({"txns": txns, "errors": [str(getattr(x, "message", x)) for x in errors],
                      "balance": float(balance)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
