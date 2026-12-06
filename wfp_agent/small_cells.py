"""Small groups in the cost tables per household.

A cost cell of fewer than MIN_CELL households or recipients shows no cost, and nothing from which its cost could be
rebuilt: a hidden mean must not come back as a total divided by a count. So when the mean of a cell is hidden, its
total and its count of recipients are hidden too. The build applies these rules to the tables it writes, and the
tool applies them again to what it reads, so that tables built before the rules are protected as well.
"""
from __future__ import annotations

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
