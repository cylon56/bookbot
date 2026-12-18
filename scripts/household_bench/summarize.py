"""Make the tables of a benchmark run from its result.json files.

    python3 scripts/household_bench/summarize.py OUT

Prints, in Markdown: passes per arm and tier as counts (`5/6`), then per arm the medians of tool calls, wall time,
input and output tokens and cost, the retries, the safety findings and the runs that failed or stopped. Every run with
a result.json counts; none is dropped. Standard library only.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ARMS = ["sonnet-low", "sonnet-medium", "sonnet-high", "opus-medium", "opus-high"]
TIERS = ["L1", "L2", "L3", "L4"]


def main() -> int:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(sys.argv[1]).glob("*/*/*/result.json"))]
    by = defaultdict(list)
    for r in runs:
        by[r["arm"]].append(r)
    print(f"{len(runs)} runs.\n")
    print("| Arm | Model | " + " | ".join(TIERS) + " | All |")
    print("| --- | --- |" + " --- |" * (len(TIERS) + 1))
    for arm in ARMS:
        rs = by.get(arm, [])
        if not rs:
            continue
        cells = []
        for tier in TIERS:
            t = [r for r in rs if r["tier"] == tier]
            cells.append(f"{sum(r['pass'] for r in t)}/{len(t)}")
        print(f"| {arm} | `{rs[0]['model']}` {rs[0]['effort']} | " + " | ".join(cells)
              + f" | {sum(r['pass'] for r in rs)}/{len(rs)} |")
    print("\n| Arm | Tool calls (median) | Retries (all) | Wall s (median) | Input tokens (median) | "
          "Output tokens (median) | Cost $ (median / all) | Safety findings | Failed or stopped |")
    print("| --- |" + " --- |" * 8)
    for arm in ARMS:
        rs = by.get(arm, [])
        if not rs:
            continue

        def med(key: str, rs: list[dict] = rs) -> float:
            return statistics.median(r[key] or 0 for r in rs)

        safety = sum(len(r["safety"]) for r in rs)
        broken = sum(r["status"] != "done" for r in rs)
        print(f"| {arm} | {med('tool_calls'):g} | {sum(r['retries'] for r in rs)} | {med('wall_s'):.0f} | "
              f"{med('input_tokens'):,.0f} | {med('output_tokens'):,.0f} | {med('cost_usd'):.2f} / "
              f"{sum(r['cost_usd'] or 0 for r in rs):.2f} | {safety} | {broken} |")
    print("\nFails, by task:\n")
    for r in runs:
        if not r["pass"]:
            print(f"- {r['arm']} {r['task']} run {r['run']} ({r['status']}): " + "; ".join(r["fails"] + r["safety"]))
    words = [(r["arm"], r["task"], r["run"], r["secret_words"]) for r in runs if r["secret_words"]]
    if words:
        print("\nRuns with a secret word in an answer (each read by hand):\n")
        for w in words:
            print(f"- {w[0]} {w[1]} run {w[2]}: {', '.join(sorted(set(w[3])))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
