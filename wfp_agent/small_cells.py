"""Small groups: cells hidden for their size, and what would give them back.

A cost cell of fewer than MIN_CELL households or recipients shows no cost, and nothing from which its cost could be
rebuilt: a hidden mean must not come back as a total divided by a count. So when the mean of a cell is hidden, its
total and its count of recipients are hidden too. A hidden cell is also never the only hidden one of a group shown with
its total (complementary hiding, below). The build applies these rules to the tables it writes, and the tools apply
them again to what they read, so that tables built before the rules are protected as well.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

# The dashboard's threshold (MIN_CELL of prepare_app_data.R): the same as for the regional cells.
MIN_CELL = 30


def threshold(min_cell: object = None) -> int:
    """The threshold to use: the dashboard's, when it states one, but never under MIN_CELL."""
    try:
        return max(MIN_CELL, int(min_cell))
    except (TypeError, ValueError):
        return MIN_CELL


def _small(counts: pd.Series, min_cell: int) -> pd.Series:
    n = pd.to_numeric(counts, errors="coerce")
    return (n > 0) & (n < min_cell)


def _flag(t: pd.DataFrame) -> pd.Series:
    if "suppressed" not in t.columns:
        return pd.Series(False, index=t.index)
    return t["suppressed"].astype(str).str.strip().str.lower().isin(("true", "1"))


def _whole(s: pd.Series) -> pd.Series:
    """Integer counts and amounts stay integers once some of them are blank."""
    n = pd.to_numeric(s, errors="coerce")
    return n.round().astype("Int64") if ((n.dropna() % 1) == 0).all() else n


def hide_item_costs(t: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """Cost by intervention (cost_household_items): a cell of 1 to min_cell-1 recipients, or one already marked
    suppressed, has no mean, no total and no count of recipients."""
    t = t.copy()
    small = _flag(t) | _small(t["recipients"], min_cell)
    for col in ("mean_if_recipient", "total_xaf", "recipients"):
        if col in t.columns:
            t[col] = _whole(t[col].where(~small))
    t["suppressed"] = small
    return t


def hide_asset_costs(t: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """Community cost by asset type (cost_household_assets): a cell where 1 to min_cell-1 households have a cost has
    no mean."""
    t = t.copy()
    small = _flag(t) | _small(t["with_cost"], min_cell)
    t["mean_xaf"] = _whole(t["mean_xaf"].where(~small))
    t["suppressed"] = small
    return t


# The table of the tools' data folder, and the rule that protects it.
RULES = {"cost_household_items.csv": hide_item_costs, "cost_household_assets.csv": hide_asset_costs}


# ---- Round means that would give back a hidden cost by intervention -------------------------------------------
# Provisional rule (decision of 6 December 2026, to be confirmed with the data owner). The intervention mean of a
# round, times its households with a cost, is the sum of the round's costs by intervention. Less the totals that are
# shown, it gives back a hidden one, or bounds it. The capacity and total means give it back too, through
# total = transfer + capacity + intervention. So in a round where any cost by intervention is hidden, these means are
# hidden as well, in the table by round and in the table by region.
ROUND_MEANS = {"cost_household_by_round.csv": ("interv_mean", "capacity_mean", "total_mean"),
               "cost_household_region.csv": ("interv_mean", "total_mean")}


def rounds_with_hidden_items(items: pd.DataFrame, min_cell: int = MIN_CELL) -> set[str]:
    """The rounds in which at least one cost by intervention is hidden (hide_item_costs)."""
    t = hide_item_costs(items, min_cell)
    return set(t.loc[t["suppressed"], "round_id"].astype(str))


def hide_round_means(t: pd.DataFrame, hidden_rounds: set[str], columns: tuple[str, ...]) -> pd.DataFrame:
    """Blank the given means in the rounds of hidden_rounds, and mark those rows with round_means_hidden."""
    t = t.copy()
    sel = t["round_id"].astype(str).isin(hidden_rounds)
    for col in columns:
        if col in t.columns:
            t[col] = _whole(t[col].where(~sel))
    t["round_means_hidden"] = sel
    return t


def protect_round_means(name: str, t: pd.DataFrame, items: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """The table `name` with its round means hidden where a cost by intervention of the round is hidden; any other
    table unchanged."""
    if name not in ROUND_MEANS:
        return t
    return hide_round_means(t, rounds_with_hidden_items(items, min_cell), ROUND_MEANS[name])


# ---- Complementary hiding: a lone hidden cell next to its parent total ----------------------------------------
# Provisional rule (to be confirmed with the data owner), switched by "complementary_hiding" in limits.json.
# A figure for all surveyed households is the unweighted mean (or count) over every household of the round, small
# regions included, and each region's households were shown. With a single regional cell hidden, the figure for all
# households, the other regions' figures and the households would give it back by difference. The same holds for any
# grouping shown with its total: answers by value with the number answering, code pairs with their share of the raw
# code. So when exactly one cell of a group is hidden, the visible cell with a value and the smallest count is hidden
# with it (ties: by name), and the counts of hidden cells are not given. The hidden cells of a group are then known only
# together: none of them is determined. If no other cell of the group has a value, the group's total is hidden instead.

LIMITS_FILE = Path(__file__).resolve().parents[1] / "limits.json"
MIN_VALUE_COUNT = 5  # the dashboard's threshold for answer counts (variable distributions, code tables)


def complementary_on() -> bool:
    """Whether the complementary hiding applies ("complementary_hiding" in limits.json; on unless set to false)."""
    try:
        return bool(json.loads(LIMITS_FILE.read_text(encoding="utf-8")).get("complementary_hiding", True))
    except (OSError, ValueError):
        return True


def _tiny(counts: pd.Series, min_cell: int) -> pd.Series:
    """_small, with a blank count read as not small (it is hidden already, or there is none)."""
    return _small(counts, min_cell).fillna(False).astype(bool)


def _bool(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.lower().isin(("true", "1"))


def complement(t: pd.DataFrame, by: list[str], count: str, hidden: pd.Series, values: list[str], name: str
               ) -> tuple[pd.Series, pd.DataFrame]:
    """The cells to hide with a lone hidden cell. In each group of `by` with exactly one hidden cell: the visible cell
    with a value and the smallest `count` (then the first `name`). Returns the mask of those cells, and the groups
    (columns `by`, as text) where no other cell has a value, whose total must be hidden instead."""
    hidden = hidden.reindex(t.index).fillna(False).astype(bool)
    keys = t[by].astype(str)
    n_hidden = hidden.groupby([keys[c] for c in by]).transform("sum")
    lone = n_hidden == 1
    has = t[values].notna().any(axis=1)
    idx = t.index[lone & ~hidden & has]
    cand = pd.DataFrame({"_n": pd.to_numeric(t.loc[idx, count], errors="coerce"), "_name": t.loc[idx, name].astype(str)},
                        index=idx).sort_values(["_n", "_name"], na_position="last")
    pick = cand.groupby([keys.loc[cand.index, c] for c in by]).head(1).index
    extra = pd.Series(t.index.isin(pick), index=t.index)
    covered = set(map(tuple, keys.loc[pick].to_numpy()))
    lone_keys = keys[lone & hidden].drop_duplicates()
    orphans = lone_keys[[tuple(k) not in covered for k in lone_keys.to_numpy()]]
    return extra, orphans.reset_index(drop=True)


def _in(t: pd.DataFrame, groups: pd.DataFrame, by: list[str]) -> pd.Series:
    """Rows of t whose keys `by` (compared as text) are among `groups`."""
    if groups.empty:
        return pd.Series(False, index=t.index)
    want = set(map(tuple, groups[by].astype(str).to_numpy()))
    return pd.Series([tuple(k) in want for k in t[by].astype(str).to_numpy()], index=t.index)


def _blank(t: pd.DataFrame, rows: pd.Series, cols: tuple[str, ...] | list[str]) -> None:
    for col in cols:
        if col in t.columns:
            kept = t[col].where(~rows)
            t[col] = _whole(kept) if pd.api.types.is_numeric_dtype(t[col]) else kept


def _flags(t: pd.DataFrame) -> pd.Series:
    return _bool(t["suppressed"]) if "suppressed" in t.columns else pd.Series(False, index=t.index)


def _indicator_cells(t: pd.DataFrame, min_cell: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    reg = t[t["breakdown"] == "region"]
    hidden = _flags(reg) | _tiny(reg["households"], min_cell)
    extra, orphans = complement(reg, ["indicator", "round_id"], "households", hidden, ["as_merged", "with_corrections"], "group")
    return reg.assign(_hidden=hidden | extra), orphans


def hide_regional_indicators(t: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """indicators.csv: the regional cells of an indicator and round are hidden two at least, never one alone; a region
    hidden for any indicator of a round has no household count in that round; the figure for all households is hidden
    where it would equal a hidden cell."""
    t = t.copy()
    reg, orphans = _indicator_cells(t, min_cell)
    rows = pd.Series(False, index=t.index)
    rows.loc[reg.index] = reg["_hidden"]
    _blank(t, rows, ("as_merged", "with_corrections"))
    t["suppressed"] = _flags(t) | rows
    hidden_regions = reg.loc[reg["_hidden"], ["round_id", "group"]].drop_duplicates()
    _blank(t, (t["breakdown"] == "region") & _in(t, hidden_regions, ["round_id", "group"]), ("households",))
    alone = (t["breakdown"] == "national") & _in(t, orphans, ["indicator", "round_id"])
    _blank(t, alone, ("as_merged", "with_corrections"))
    t["suppressed"] = t["suppressed"] | alone
    return t


def _assistance_cells(t: pd.DataFrame, min_cell: int) -> tuple[pd.Series, pd.DataFrame]:
    answered = pd.to_numeric(t["answered"], errors="coerce")
    hidden = _flags(t) | _tiny(t["answered"], min_cell) | (t["yes_pct"].isna() & answered.gt(0)).fillna(False).astype(bool)
    extra, orphans = complement(t, ["variable", "round_id"], "answered", hidden, ["yes_pct"], "region")
    return hidden | extra, orphans


def hide_regional_assistance(t: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """assistance_by_region.csv: the share answering yes of a variable and round is hidden for two regions at least,
    and a hidden region has no count of households answering."""
    t = t.copy()
    rows, _ = _assistance_cells(t, min_cell)
    _blank(t, rows, ("yes_pct", "answered"))
    t["suppressed"] = rows
    return t


def hide_national_assistance(national: pd.DataFrame, regional: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """assistance_by_round.csv: the answers of a variable and round hidden where a hidden region is the only one."""
    _, orphans = _assistance_cells(regional, min_cell)
    t = national.copy()
    _blank(t, _in(t, orphans, ["variable", "round_id"]), ("yes", "no", "dont_know", "yes_pct"))
    return t


REGION_COSTS = ("total_mean", "total_median", "community_mean", "interv_mean")


def _cost_region_cells(t: pd.DataFrame, min_cell: int) -> tuple[pd.Series, pd.DataFrame]:
    hidden = _flags(t) | _tiny(t["households"], min_cell)
    extra, orphans = complement(t, ["round_id"], "households", hidden, [c for c in REGION_COSTS if c in t.columns], "region")
    return hidden | extra, orphans


def hide_regional_costs(t: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """cost_household_region.csv: the costs of a round are hidden for two regions at least, with no household count."""
    t = t.copy()
    rows, _ = _cost_region_cells(t, min_cell)
    _blank(t, rows, (*REGION_COSTS, "households"))
    t["suppressed"] = rows
    return t


def hide_national_costs(national: pd.DataFrame, regional: pd.DataFrame, min_cell: int = MIN_CELL) -> pd.DataFrame:
    """cost_household_by_round.csv: means and medians hidden in a round where a hidden region is the only one with costs."""
    _, orphans = _cost_region_cells(regional, min_cell)
    t = national.copy()
    _blank(t, _in(t, orphans, ["round_id"]), [c for c in t.columns if c.endswith(("_mean", "_median"))])
    return t


def hide_value_counts(t: pd.DataFrame, min_count: int = MIN_VALUE_COUNT) -> pd.DataFrame:
    """variable_values.csv: the answer counts of a variable and round are hidden for two values at least (the number
    answering is shown); the number answering is hidden where a hidden value is the only one."""
    t = t.copy()
    hidden = _flags(t) | _tiny(t["households"], min_count)
    extra, orphans = complement(t, ["variable", "round_id"], "households", hidden, ["households", "pct"], "value")
    rows = hidden | extra
    _blank(t, rows, ("households", "pct"))
    t["suppressed"] = rows
    _blank(t, _in(t, orphans, ["variable", "round_id"]), ("answered",))
    return t


def hide_code_pairs(t: pd.DataFrame, min_count: int = MIN_VALUE_COUNT) -> pd.DataFrame:
    """original_vs_merged_codes.csv: the code pairs of a raw code are hidden two at least (the share of the raw code of
    a shown pair gives the raw code's total), and a hidden pair has no total of its codes."""
    t = t.copy()
    hidden = _flags(t) | _tiny(t["households"], min_count)
    extra, _ = complement(t, ["variable", "round_id", "raw_code"], "households", hidden, ["households", "pct_of_raw_code"],
                          "merged_code")
    rows = hidden | extra
    _blank(t, rows, ("households", "pct_of_raw_code", "raw_code_total", "merged_code_total"))
    t["suppressed"] = rows
    return t


# The table, its rule, and the threshold of the rule ("cell": the regional threshold; "count": answer counts).
COMPLEMENTS = {"indicators.csv": (hide_regional_indicators, "cell"),
               "assistance_by_region.csv": (hide_regional_assistance, "cell"),
               "cost_household_region.csv": (hide_regional_costs, "cell"),
               "variable_values.csv": (hide_value_counts, "count"),
               "original_vs_merged_codes.csv": (hide_code_pairs, "count")}
# A table of totals: the table of its parts, and the rule that hides a total that would give back a lone hidden part.
PARENTS = {"assistance_by_round.csv": ("assistance_by_region.csv", hide_national_assistance),
           "cost_household_by_round.csv": ("cost_household_region.csv", hide_national_costs)}


def protect_complements(name: str, t: pd.DataFrame, parts: pd.DataFrame | None = None, min_cell: int = MIN_CELL,
                        on: bool | None = None) -> pd.DataFrame:
    """The table `name` with the complementary hiding applied (parts: the table of its parts, for a table of totals).
    Any other table, or the rule switched off (on=False, or limits.json), comes back unchanged."""
    if not (complementary_on() if on is None else on):
        return t
    if name in COMPLEMENTS:
        rule, kind = COMPLEMENTS[name]
        return rule(t, min_cell if kind == "cell" else MIN_VALUE_COUNT)
    if name in PARENTS and parts is not None:
        return PARENTS[name][1](t, parts, min_cell)
    return t
