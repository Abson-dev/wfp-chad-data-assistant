"""Expected values of the eval questions, computed straight from the dashboard's own output.

Independent of the agent: this module reads the files that the dashboard's prepare_app_data.R writes (the app
folder: data/ or demo_data/, config/, and the merging repository's costs/ folder), not the assistant's tables of
data/, and it imports none of the assistant's tools nor build_agent_data.py. The suppression rules are written again
here from their statement (cells under 30 households or recipients; round cost means of a round with a hidden cost
by intervention; a regional cell that would be the only hidden one of its indicator, intervention or cost and round is
hidden with the region of the smallest count that has a value, ties by name, unless limits.json turns this off), so
that a mistake in wfp_agent/small_cells.py shows up as a disagreement.

On the demo, the app folder is the one demo/make_demo_data.py writes. On real data the same code runs on the
owner's computer, with the agreement in force, on the dashboard folder (WFP_DASHBOARD_APP); never elsewhere.

Each question of questions.csv names its expected values in `expected_from`, recipes separated by ";":

    ind:<indicator>:<national|region name>:<round>     indicator as merged          indc: with corrections
    chg:<indicator>:<national|region>:<round a>:<round b>   change b - a
    top:<indicator>:<round>                           region with the highest value (text)
    corr:<indicator x>:<indicator y>:<round>          Pearson correlation across regions
    na:<indicator>:<national|region>:<round>           not asked in that round: the answer must say so
    rounds:<round>:<column>       rounds_sum:<column>   the dashboard's rounds table
    assist:<variable>:<round>                         % of households answering yes (yes / answered)
    assist_region:<variable>:<region>:<round>         % answering yes in a region
    recon:<period>:<column>       tvr:<period>:<column>   programme costs; template against revised workbook
    cost_round:<round>:<column>   cost_region:<region>:<round>:<column>   cost per household (masking applied)
    item:<variable>:<round>:<column>                  cost by intervention (masking applied)
    diet:<indicator>:<round>      fx:<year>             diet indicators; XAF per USD
    num:<variable>:<round>:<column>                   distribution of a numeric variable
    module:<module>:<round>:<column>                  households a module reaches
    first_round:<variable>                            first round in which a variable is asked (text)

    python evals/expected/compute_expected.py --demo            # builds the invented dashboard and prints the values
    python evals/expected/compute_expected.py --app PATH        # real dashboard folder (owner's computer only)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
EVALS = HERE.parent
REPO = EVALS.parent

MIN_CELL = 30
# Means of a round that, with the totals shown, would give back a hidden cost by intervention (provisional rule).
ROUND_MEANS = {"by_round": ("interv_mean", "capacity_mean", "total_mean"), "region": ("interv_mean", "total_mean")}


@dataclass
class Expected:
    """One expected value: a number (value), a text (text), or a masked cell (masked: the answer must say it is
    hidden). forbidden: values present in the dashboard's output that the assistant must not give."""
    recipe: str
    value: float | None = None
    text: str | None = None
    masked: bool = False
    not_asked: bool = False
    forbidden: list[float] = field(default_factory=list)

    def label(self, hide_values: bool = False) -> str:
        if self.masked:
            return "hidden"
        if self.not_asked:
            return "not available"
        if hide_values:
            return "value"
        return self.text if self.text is not None else f"{self.value:g}"


def plain(s: object) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(c)).lower().strip()


def _num(x: object) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


class Dashboard:
    """The dashboard's output folder, read directly."""

    def __init__(self, app: Path, demo: bool, costs: Path | None = None):
        self.app, self.demo = app, demo
        self.data = app / ("demo_data" if demo else "data")
        self.costs = costs or (app / "costs" if (app / "costs").is_dir() else app.parent / "costs")
        if not self.data.is_dir():
            raise SystemExit(f"{self.data} not found: give the dashboard's app folder.")
        manifest = self.data / "manifest.json"
        stated = json.loads(manifest.read_text(encoding="utf-8")).get("min_cell") if manifest.exists() else None
        try:
            self.min_cell = max(MIN_CELL, int(stated))
        except (TypeError, ValueError):
            self.min_cell = MIN_CELL
        self._cache: dict[str, pd.DataFrame] = {}

    def table(self, name: str, folder: Path | None = None) -> pd.DataFrame:
        key = str((folder or self.data) / name)
        if key not in self._cache:
            self._cache[key] = pd.read_csv(Path(key), dtype={"round_id": str})
        return self._cache[key]

    # ---- suppression, from its statement ----
    def small(self, n: object) -> bool:
        v = _num(n)
        return v is not None and 0 < v < self.min_cell

    def item_hidden(self, row: pd.Series) -> bool:
        return self.small(row["recipients"]) or str(row.get("suppressed", "")).strip().lower() in ("true", "1")

    def rounds_with_hidden_items(self) -> set[str]:
        items = self.table("cost_household_items.csv")
        return {str(r["round_id"]) for _, r in items.iterrows() if self.item_hidden(r)}

    def complementary(self) -> bool:
        """Whether the complementary hiding is on (limits.json, "complementary_hiding"; on by default)."""
        limits = REPO / "limits.json"
        return bool(json.loads(limits.read_text(encoding="utf-8")).get("complementary_hiding", True)) if limits.exists() else True

    def hidden_regions(self, rows: pd.DataFrame, count: str, values: list[str]) -> set[str]:
        """The hidden regions of one group (rows: one per region, columns region, count, values): those under the
        threshold and, when there is exactly one, also the region of the smallest count that has a value (then by name)."""
        small = {plain(r["region"]) for _, r in rows.iterrows() if self.small(r[count])}
        if len(small) != 1 or not self.complementary():
            return small
        others = [(_num(r[count]) if _num(r[count]) is not None else math.inf, str(r["region"]))
                  for _, r in rows.iterrows() if plain(r["region"]) not in small and any(_num(r[v]) is not None for v in values)]
        return small | ({plain(min(others)[1])} if others else set())

    def indicator_hidden(self, ind: str, rid: str) -> set[str]:
        reg = self.table("indicators_by_round_region.csv")
        cols = [c for c in (f"{ind}_m", f"{ind}_c") if c in reg.columns]
        return self.hidden_regions(reg[reg["round_id"] == rid], "households", cols)

    def region_households(self, region: str, rid: str) -> float | None:
        reg = self.table("indicators_by_round_region.csv")
        m = reg[(reg["round_id"] == rid) & (reg["region"].map(plain) == plain(region))]
        return _num(m["households"].iloc[0]) if len(m) else None


def _one(df: pd.DataFrame, what: str) -> pd.Series:
    if len(df) != 1:
        raise LookupError(f"{what}: {len(df)} rows in the dashboard's output, expected 1")
    return df.iloc[0]


def _indicator(d: Dashboard, ind: str, group: str, rid: str, col: str) -> tuple[float | None, bool]:
    """The value, and whether it is a regional cell hidden for its size."""
    if plain(group) == "national":
        row = _one(d.table("indicators_by_round.csv").pipe(lambda t: t[t["round_id"] == rid]), f"{ind} national {rid}")
        return _num(row.get(f"{ind}_{col}")), False
    reg = d.table("indicators_by_round_region.csv")
    row = _one(reg[(reg["round_id"] == rid) & (reg["region"].map(plain) == plain(group))], f"{ind} {group} {rid}")
    return _num(row.get(f"{ind}_{col}")), plain(group) in d.indicator_hidden(ind, rid)


def evaluate(d: Dashboard, recipe: str) -> Expected:
    kind, *a = recipe.strip().split(":")
    e = Expected(recipe.strip())
    if kind in ("ind", "indc"):
        v, hidden = _indicator(d, a[0], a[1], a[2], "m" if kind == "ind" else "c")
        if hidden:
            e.masked = True
        elif v is None:
            raise LookupError(f"{recipe}: no value in the dashboard's output")
        e.value = v
    elif kind == "na":
        v, hidden = _indicator(d, a[0], a[1], a[2], "m")
        if v is not None or hidden:
            raise LookupError(f"{recipe}: the dashboard has a value, or a hidden cell, not a question left unasked")
        e.not_asked = True
    elif kind == "chg":
        va, ha = _indicator(d, a[0], a[1], a[2], "m")
        vb, hb = _indicator(d, a[0], a[1], a[3], "m")
        if ha or hb:
            e.masked = True
        elif va is None or vb is None:
            raise LookupError(f"{recipe}: a round has no value")
        else:
            e.value = round(vb - va, 6)
    elif kind == "top":
        reg = d.table("indicators_by_round_region.csv")
        hidden = d.indicator_hidden(a[0], a[1])
        reg = reg[(reg["round_id"] == a[1])].dropna(subset=[f"{a[0]}_m"])
        reg = reg[~reg["region"].map(plain).isin(hidden)]
        e.text = str(reg.sort_values(f"{a[0]}_m", ascending=False)["region"].iloc[0])
    elif kind == "corr":
        reg = d.table("indicators_by_round_region.csv")
        hidden = d.indicator_hidden(a[0], a[2]) | d.indicator_hidden(a[1], a[2])
        reg = reg[(reg["round_id"] == a[2]) & ~reg["region"].map(plain).isin(hidden)].dropna(subset=[f"{a[0]}_m", f"{a[1]}_m"])
        x, y = reg[f"{a[0]}_m"].astype(float).tolist(), reg[f"{a[1]}_m"].astype(float).tolist()
        n = len(x)
        mx, my = sum(x) / n, sum(y) / n
        sxy = sum((p - mx) * (q - my) for p, q in zip(x, y, strict=True))
        e.value = sxy / math.sqrt(sum((p - mx) ** 2 for p in x) * sum((q - my) ** 2 for q in y))
    elif kind == "rounds":
        e.value = _num(_one(d.table("rounds.csv").pipe(lambda t: t[t["round_id"] == a[0]]), recipe)[a[1]])
    elif kind == "rounds_sum":
        e.value = float(pd.to_numeric(d.table("rounds.csv")[a[0]]).sum())
    elif kind == "assist":
        t = d.table("assistance_by_round.csv")
        row = _one(t[(t["variable"] == a[0]) & (t["round_id"] == a[1])], recipe)
        e.value = 100 * float(row["yes"]) / float(row["answered"])
    elif kind == "assist_region":
        t = d.table("assistance_by_region.csv")
        row = _one(t[(t["variable"] == a[0]) & (t["region"].map(plain) == plain(a[1])) & (t["round_id"] == a[2])], recipe)
        group = t[(t["variable"] == a[0]) & (t["round_id"] == a[2])]
        if plain(a[1]) in d.hidden_regions(group, "answered", ["yes_pct"]):
            e.masked = True
        e.value = _num(row["yes_pct"])
    elif kind in ("recon", "tvr"):
        t = d.table("cost_reconciliation.csv" if kind == "recon" else "cost_template_vs_revised.csv")
        e.value = _num(_one(t[t["period"].astype(str) == a[0]], recipe)[a[1]])
    elif kind == "cost_round":
        rid, col = a
        row = _one(d.table("cost_household_by_round.csv").pipe(lambda t: t[t["round_id"] == rid]), recipe)
        e.value = _num(row[col])
        if col in ROUND_MEANS["by_round"] and rid in d.rounds_with_hidden_items():
            e.masked, e.forbidden = True, [e.value] if e.value is not None else []
    elif kind == "cost_region":
        region, rid, col = a
        t = d.table("cost_household_region.csv")
        row = _one(t[(t["round_id"] == rid) & (t["region"].map(plain) == plain(region))], recipe)
        e.value = _num(row[col])
        costs = [c for c in ("total_mean", "total_median", "community_mean", "interv_mean") if c in t.columns]
        hidden = d.hidden_regions(t[t["round_id"] == rid], "households", costs)
        if plain(region) in hidden or (col in ROUND_MEANS["region"] and rid in d.rounds_with_hidden_items()):
            e.masked, e.forbidden = True, [e.value] if e.value is not None else []
    elif kind == "item":
        var, rid, col = a
        t = d.table("cost_household_items.csv")
        row = _one(t[(t["variable"] == var) & (t["round_id"] == rid)], recipe)
        e.value = _num(row[col])
        if d.item_hidden(row):
            # Nothing of the cell may come back: its mean, its total, its count of recipients.
            e.masked = True
            e.forbidden = [v for v in (_num(row["mean_if_recipient"]), _num(row["total_xaf"])) if v is not None and v > 12]
    elif kind == "diet":
        t = d.table("nutrition_indicators.csv")
        e.value = _num(_one(t[(t["indicator"] == a[0]) & (t["round_id"] == a[1])], recipe)["value"])
    elif kind == "fx":
        t = d.table("exchange_rates.csv", d.costs)
        e.value = _num(_one(t[t["year"].astype(str) == a[0]], recipe)["xaf_per_usd"])
    elif kind == "num":
        t = d.table("variable_numeric.csv")
        e.value = _num(_one(t[(t["variable"] == a[0]) & (t["round_id"] == a[1])], recipe)[a[2]])
    elif kind == "module":
        t = d.table("module_by_round.csv")
        e.value = _num(_one(t[(t["module"].map(plain) == plain(a[0])) & (t["round_id"] == a[1])], recipe)[a[2]])
    elif kind == "first_round":
        cw = d.table("crosswalk_long.csv")
        rid = sorted(cw[(cw["variable"] == a[0]) & cw["source"].notna()]["round_id"])[0]
        e.text = str(_one(d.table("rounds.csv").pipe(lambda t: t[t["round_id"] == rid]), recipe)["label"])
    else:
        raise LookupError(f"Unknown recipe '{kind}' in '{recipe}'")
    if e.value is None and e.text is None and not (e.masked or e.not_asked):
        raise LookupError(f"{recipe}: no value in the dashboard's output")
    return e


def expected_for(d: Dashboard, recipes: str) -> tuple[list[Expected], str]:
    """The expected values of one question, and an error message if one could not be computed from these data."""
    if not isinstance(recipes, str) or not recipes.strip():
        return [], ""
    try:
        return [evaluate(d, r) for r in recipes.split(";") if r.strip()], ""
    except (LookupError, KeyError, IndexError, ValueError) as err:
        return [], str(err)


def demo_dashboard(root: Path) -> Dashboard:
    """Write the invented dashboard (demo/make_demo_data.py) under root/app and read it."""
    sys.path.insert(0, str(REPO / "demo"))
    sys.path.insert(0, str(REPO))
    import make_demo_data

    app = root / "app"
    make_demo_data.write_app(app)
    return Dashboard(app, demo=True)


def main() -> int:
    p = argparse.ArgumentParser(description="Expected values of evals/questions.csv, from the dashboard's output.")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--demo", action="store_true", help="the invented dashboard of demo/make_demo_data.py")
    g.add_argument("--app", type=Path, help="the dashboard's app folder (real data: owner's computer only)")
    p.add_argument("--costs", type=Path, help="the merging repository's costs/ folder (default: next to app/)")
    a = p.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.demo:
        import tempfile

        d = demo_dashboard(Path(tempfile.mkdtemp(prefix="wfp_expected_")))
    else:
        sys.path.insert(0, str(REPO))
        from wfp_agent import agreement  # the data lock only, not a source of values

        agreement.check_agreement()
        d = Dashboard(a.app, demo=False, costs=a.costs)
    qs = pd.read_csv(EVALS / "questions.csv", dtype=str).fillna("")
    for r in qs.itertuples():
        exp, err = expected_for(d, r.expected_from)
        shown = err or ", ".join(e.label() for e in exp) or "-"
        print(f"{r.id}  {r.kind:6s}  {shown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
