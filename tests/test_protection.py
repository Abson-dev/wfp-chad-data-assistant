"""What the tools must never give the model: a single household's value, or anything a hidden cell can be rebuilt from.
On the invented dashboard in demo/, which has a raw column range, an intervention with one recipient and an asset
type with three households, as the real dashboard can."""
import os
from itertools import combinations
from pathlib import Path

import pandas as pd
import pytest

from wfp_agent import small_cells, tools

app_dir = os.environ.get("WFP_TEST_APP")
demo_only = pytest.mark.skipif(not app_dir, reason="needs the invented dashboard")


def dashboard(name):
    return pd.read_csv(Path(app_dir) / "demo_data" / name)


# ---- The range of a raw column is two households' values ---------------------------------------------------

def test_the_crosswalk_has_no_range():
    assert "range" not in pd.read_csv(tools.DATA / "crosswalk.csv", nrows=0).columns


@demo_only
def test_trace_variable_sends_no_minimum_or_maximum():
    ranges = dashboard("crosswalk_long.csv").dropna(subset=["range"])
    assert len(ranges) and ranges["range"].str.contains(" to ").all()  # the dashboard has them
    for variable in ranges["variable"].unique():
        out = tools.trace_variable.call({"variable": variable})
        assert out.startswith("result_id:")
        assert not any(r in out for r in ranges.loc[ranges["variable"] == variable, "range"]), variable
        assert "range" not in tools.RESULTS[out.split()[1]]["rows"].columns


# ---- A hidden cost cell cannot be rebuilt ------------------------------------------------------------------

def hidden_items(t):
    return t[t["suppressed"].astype(bool)]


@demo_only
def test_the_dashboard_has_small_cost_cells():
    items = dashboard("cost_household_items.csv")
    assert ((items["recipients"] == 1) & items["total_xaf"].notna()).any()  # one household's cost, as the dashboard writes it
    assets = dashboard("cost_household_assets.csv")
    assert ((assets["with_cost"].between(1, 29)) & assets["mean_xaf"].notna()).any()


def test_a_hidden_item_cost_has_no_total_and_no_count(rows):
    t, text = rows(tools.get_household_costs, view="items")
    hidden = hidden_items(t)
    assert len(hidden) or not app_dir
    assert hidden[["mean_if_recipient", "total_xaf", "recipients"]].isna().all().all()
    # Every cell with 1 to 29 recipients is hidden; no shown total is one small group's.
    shown = t[~t["suppressed"].astype(bool)]
    assert not shown["recipients"].between(1, small_cells.MIN_CELL - 1).any()
    assert tools.HIDDEN_COSTS.format(n=small_cells.MIN_CELL) in tools.RESULTS[text.split()[1]]["cautions"]


def test_no_hidden_mean_can_be_rebuilt_from_what_the_tool_gives(rows):
    """For each hidden cell, try every pair of columns the tool returns for it: none may be a total and a count."""
    t, _ = rows(tools.get_household_costs, view="items")
    for _, r in hidden_items(t).iterrows():
        numbers = {c: r[c] for c in t.columns if isinstance(r[c], int | float) and not pd.isna(r[c])}
        for a, b in combinations(numbers, 2):
            assert {a, b} != {"total_xaf", "recipients"}, r.to_dict()
        assert "mean_if_recipient" not in numbers and "total_xaf" not in numbers


def test_a_small_asset_cost_is_hidden(rows):
    t, text = rows(tools.get_household_costs, view="assets")
    small = t["with_cost"].between(1, small_cells.MIN_CELL - 1)
    assert (small.any() or not app_dir) and t.loc[small, "mean_xaf"].isna().all() and t.loc[small, "suppressed"].all()
    assert t.loc[~small & (t["with_cost"] >= small_cells.MIN_CELL), "mean_xaf"].notna().all()
    assert tools.HIDDEN_COSTS.format(n=small_cells.MIN_CELL) in tools.RESULTS[text.split()[1]]["cautions"]


@demo_only
def test_the_tool_protects_tables_built_before_the_rule(rows, monkeypatch):
    """The dashboard's own tables, as an older build copied them: the tool hides the small cells itself."""
    raw = {"cost_household_items.csv": dashboard("cost_household_items.csv"),
           "cost_household_assets.csv": dashboard("cost_household_assets.csv")}
    table = tools._table
    monkeypatch.setattr(tools, "_table", lambda name: raw[name] if name in raw else table(name))
    items, _ = rows(tools.get_household_costs, view="items")
    assert hidden_items(items)[["total_xaf", "recipients"]].isna().all().all()
    assets, _ = rows(tools.get_household_costs, view="assets")
    assert assets.loc[assets["with_cost"].between(1, 29), "mean_xaf"].isna().all()


def test_the_rules_on_synthetic_tables():
    items = pd.DataFrame({"round_id": ["R01"] * 4, "asked": [500] * 4, "recipients": [1, 29, 30, 0],
                          "mean_if_recipient": [None, None, 41000.0, None], "total_xaf": [250000, 900000, 1230000, 0],
                          "suppressed": [True, True, False, False]})
    out = small_cells.hide_item_costs(items)
    assert out["total_xaf"].isna().tolist() == [True, True, False, False]
    assert out["recipients"].isna().tolist() == [True, True, False, False]
    assert out["suppressed"].tolist() == [True, True, False, False]
    assets = pd.DataFrame({"round_id": ["R01"] * 3, "households": [500] * 3, "with_cost": [1, 30, 0], "mean_xaf": [500, 9000, 0]})
    out = small_cells.hide_asset_costs(assets)
    assert out["mean_xaf"].isna().tolist() == [True, False, False] and out["suppressed"].tolist() == [True, False, False]
    # A higher threshold of the dashboard is followed; a lower one is not.
    assert small_cells.threshold(50) == 50 and small_cells.threshold(10) == 30 and small_cells.threshold(None) == 30


# ---- Cautions that the tables call for ---------------------------------------------------------------------

def test_a_flag_on_the_all_surveyed_row_is_a_caution_of_the_ranking(monkeypatch):
    ind = tools._table("indicators.csv").copy()
    rid, indicator = "R10", "fcs_pb"
    rows_ = (ind["indicator"] == indicator) & (ind["round_id"] == rid)
    ind.loc[rows_, ["flagged", "flag_reason"]] = [False, None]
    ind.loc[rows_ & (ind["breakdown"] == "national"), ["flagged", "flag_reason"]] = [True, "Test defect of the national row."]
    table = tools._table
    monkeypatch.setattr(tools, "_table", lambda name: ind if name == "indicators.csv" else table(name))
    out = tools.rank_regions.call({"indicator": indicator, "round_id": rid})
    assert any("Test defect of the national row." in c for c in tools.RESULTS[out.split()[1]]["cautions"])


def test_blank_household_counts_of_lost_answers_are_a_caution(rows):
    lost = tools._table("original_vs_merged_missing.csv")
    blank = lost[lost["households"].isna()]
    assert len(blank)
    _, text = rows(tools.compare_original, variable=blank["variable"].iloc[0])
    assert tools.HIDDEN_SMALL in tools.RESULTS[text.split()[1]]["cautions"]
