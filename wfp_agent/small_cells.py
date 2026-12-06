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
