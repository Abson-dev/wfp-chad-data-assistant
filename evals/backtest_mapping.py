"""How far to trust suggest_mapping: treat each past round as new and see whether it finds the source that was used.

For each round from R02, the round and all later ones are hidden; the columns of the round's file are stood in for by
the raw columns the crosswalk maps in that round (names, labels and types), and suggest_candidates ranks them for each
harmonised variable that had a source before. A hit is a column that the merge really used. No model, no cost.

This is optimistic: a real file also has columns the merge never used, which can come ahead. The hard case is a
renamed column (none of the round's sources has a name used before): it is reported apart.

    python evals/backtest_mapping.py                 # the real tables (owner's computer, agreement)
    python evals/backtest_mapping.py --data demo     # the invented tables
    python evals/backtest_mapping.py --out evals/reports/<date>-mapping-backtest.md

The report holds rates and counts only, no variable name and no value: it can be committed.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def backtest(cw, suggest_candidates, sources) -> list[dict]:
    """One row per round: variables tried, correct source first, in the top 3, and the same for renamed columns."""
    rows = []
    for rid in sorted(cw["round_id"].dropna().unique())[1:]:
        now = cw[(cw["round_id"] == rid) & cw["source"].notna()]
        scan = (now.assign(variable=now["source"].map(sources)).explode("variable")
                .drop_duplicates("variable")[["variable", "label", "type"]].fillna(""))
        stats = {"round_id": rid, "tried": 0, "first": 0, "top3": 0, "renamed": 0, "renamed_first": 0, "renamed_top3": 0}
        for var, cell in zip(now["variable"], now["source"], strict=True):
            before = cw[(cw["variable"] == var) & (cw["round_id"] < rid) & cw["source"].notna()]
            if before.empty:
                continue
            truth = {s.lower() for s in sources(cell)}
            known = {s.lower() for c in before["source"] for s in sources(c)}
            got = [c.lower() for c in suggest_candidates(scan, cw, var, rid)["candidate"]]
            first, top3 = bool(got) and got[0] in truth, bool(truth & set(got))
            renamed = not truth & known
            stats["tried"] += 1
            stats["first"] += first
            stats["top3"] += top3
            if renamed:
                stats["renamed"] += 1
                stats["renamed_first"] += first
                stats["renamed_top3"] += top3
        rows.append(stats)
    return rows


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "-"


def report(rows: list[dict], data: str) -> str:
    lines = [f"# Backtest of suggest_mapping ({data} tables)", "",
             "Each round treated as new, with its own mapped columns as the file (optimistic: no unused column).", "",
             "| Round treated as new | Variables | Correct source first | In the top 3 | Renamed | Renamed: first | Renamed: top 3 |",
             "|---|---|---|---|---|---|---|"]
    tot = {k: sum(r[k] for r in rows) for k in ("tried", "first", "top3", "renamed", "renamed_first", "renamed_top3")}
    for r in [*rows, {"round_id": "All", **tot}]:
        lines.append(f"| {r['round_id']} | {r['tried']} | {pct(r['first'], r['tried'])} | {pct(r['top3'], r['tried'])} | "
                     f"{r['renamed']} | {pct(r['renamed_first'], r['renamed'])} | {pct(r['renamed_top3'], r['renamed'])} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data", choices=["real", "demo"], default="real")
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    if a.data == "demo":
        os.environ["WFP_AGENT_DATA"] = str(REPO / "demo_data")
    sys.path.insert(0, str(REPO))
    from wfp_agent import agreement, tools

    try:
        cw = tools._table("crosswalk.csv")
    except (agreement.AgreementError, FileNotFoundError) as exc:
        sys.exit(str(exc))
    text = report(backtest(cw, tools.suggest_candidates, tools._sources), a.data)
    print(text)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
        print(f"Written to {a.out}")


if __name__ == "__main__":
    main()
