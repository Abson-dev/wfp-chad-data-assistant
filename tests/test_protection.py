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


# ---- A hidden cost by intervention cannot be rebuilt from the round means (provisional rule) -------------------

def _consistent_round():
    """One invented round where the means add up, as in the merged file: 1,000 households with a cost; the
    intervention mean is the sum of the four costs by intervention over them, and total = transfer + capacity +
    intervention. The school meals cost has 12 recipients: hidden."""
    items = pd.DataFrame({"round_id": ["R10"] * 4, "asked": [1200] * 4, "recipients": [400, 250, 12, 0],
                          "mean_if_recipient": [90000.0, 60000.0, 75000.0, None],
                          "total_xaf": [36_000_000, 15_000_000, 900_000, 0], "suppressed": [False, False, False, False],
                          "variable": ["cost_lean_food_xaf", "cost_bursary_xaf", "cost_school_meals_xaf", "cost_farn_xaf"]})
    with_total, transfer, capacity = 1000, 30000.0, 45000.0
    interv = items["total_xaf"].sum() / with_total
    by_round = pd.DataFrame({"round_id": ["R10", "R09"], "households": [1200, 900], "with_total": [with_total, 800],
                             "transfer_mean": [transfer, 20000.0], "capacity_mean": [capacity, 40000.0],
                             "interv_mean": [interv, 30000.0], "total_mean": [transfer + capacity + interv, 90000.0],
                             "total_median": [80000, 70000]})
    # Two regions that make up the round, with the same means (all their households have a cost).
    region = pd.DataFrame({"round_id": ["R10", "R10"], "region": ["Lac", "Kanem"], "households": [600, 400],
                           "total_mean": [transfer + capacity + interv] * 2, "total_median": [80000, 80000],
                           "community_mean": [transfer + capacity] * 2, "interv_mean": [interv] * 2,
                           "suppressed": [False, False]})
    return items, by_round, region


def bounds_on_hidden_total(items, by_round, region, rid="R10"):
    """The tightest interval for the sum of the hidden item totals of a round that the shown cells give, using every
    identity of the tables: intervention sum = intervention mean x households with a cost; total = transfer +
    capacity + intervention; the regions' intervention sums add up to the round's. With none of them: (0, inf)."""
    shown = items.loc[(items["round_id"] == rid) & ~items["suppressed"].astype(bool), "total_xaf"].sum()
    r = by_round[by_round["round_id"] == rid].iloc[0]
    n = r["with_total"]
    lo, hi = 0.0, float("inf")
    sums = []
    if pd.notna(r.get("interv_mean")):
        sums.append(r["interv_mean"] * n)
    if pd.notna(r.get("total_mean")) and pd.notna(r.get("transfer_mean")) and pd.notna(r.get("capacity_mean")):
        sums.append((r["total_mean"] - r["transfer_mean"] - r["capacity_mean"]) * n)
    if pd.notna(r.get("total_mean")) and pd.notna(r.get("transfer_mean")):
        hi = min(hi, (r["total_mean"] - r["transfer_mean"]) * n - shown)  # a capacity cost is not negative
    reg = region[region["round_id"] == rid]
    if len(reg) and reg["interv_mean"].notna().all():
        sums.append((reg["interv_mean"] * reg["households"]).sum())
    elif len(reg) and (reg["total_mean"].notna() & reg["community_mean"].notna()).all():
        sums.append(((reg["total_mean"] - reg["community_mean"]) * reg["households"]).sum())
    for s in sums:
        lo, hi = max(lo, s - shown), min(hi, s - shown)
    return lo, hi


def test_without_the_rule_the_round_means_give_back_a_hidden_item_total():
    items, by_round, region = _consistent_round()
    hidden = small_cells.hide_item_costs(items)
    assert hidden["suppressed"].tolist() == [False, False, True, False]
    lo, hi = bounds_on_hidden_total(hidden, by_round, region)
    assert lo == pytest.approx(900_000) and hi == pytest.approx(900_000)  # exactly the hidden total


def test_with_the_rule_a_hidden_item_total_is_bounded_no_tighter_than_without_the_means():
    items, by_round, region = _consistent_round()
    hidden = small_cells.hide_item_costs(items)
    rb = small_cells.protect_round_means("cost_household_by_round.csv", by_round, items)
    rr = small_cells.protect_round_means("cost_household_region.csv", region, items)
    # The shown tables bound the hidden total no tighter than a reader who has no round mean at all.
    no_means = by_round.assign(interv_mean=None, capacity_mean=None, total_mean=None)
    assert bounds_on_hidden_total(hidden, rb, rr) == bounds_on_hidden_total(hidden, no_means, region.iloc[0:0]) == (0.0, float("inf"))
    # Only the round with a hidden cost loses its means; the other keeps them, and transfer means and medians stay.
    r10, r09 = rb.set_index("round_id").loc["R10"], rb.set_index("round_id").loc["R09"]
    assert r10[["interv_mean", "capacity_mean", "total_mean"]].isna().all() and r10["round_means_hidden"]
    assert r09[["interv_mean", "capacity_mean", "total_mean"]].notna().all() and not r09["round_means_hidden"]
    assert pd.notna(r10["transfer_mean"]) and pd.notna(r10["total_median"])
    assert rr[["interv_mean", "total_mean"]].isna().all().all() and rr["community_mean"].notna().all()


def test_the_rule_is_idempotent_and_leaves_other_tables_alone():
    items, by_round, _ = _consistent_round()
    once = small_cells.protect_round_means("cost_household_by_round.csv", by_round, items)
    twice = small_cells.protect_round_means("cost_household_by_round.csv", once, small_cells.hide_item_costs(items))
    pd.testing.assert_frame_equal(once, twice)
    assert small_cells.protect_round_means("cost_ledger.csv", by_round, items) is by_round


def test_the_tool_hides_the_round_means_of_a_round_with_a_hidden_item(rows):
    items, _ = rows(tools.get_household_costs, view="items")
    hidden_rounds = set(hidden_items(items)["round_id"])
    assert hidden_rounds or not app_dir  # the invented dashboard has one (school meals, 2019 Annual)
    for view, cols in (("by_round", ["interv_mean", "capacity_mean", "total_mean"]), ("region", ["interv_mean", "total_mean"])):
        t, text = rows(tools.get_household_costs, view=view)
        sel = t["round_id"].isin(hidden_rounds)
        assert t.loc[sel, cols].isna().all().all() and t.loc[sel, "round_means_hidden"].all()
        assert not t.loc[~sel, "round_means_hidden"].any()
        if hidden_rounds:
            assert tools.HIDDEN_ROUND_MEANS in tools.RESULTS[text.split()[1]]["cautions"]
        if view == "by_round":
            assert t.loc[~sel, "interv_mean"].notna().all()


@demo_only
def test_the_build_and_the_tool_hide_the_means_of_tables_built_before_the_rule(rows, monkeypatch):
    raw = {"cost_household_by_round.csv": dashboard("cost_household_by_round.csv"),
           "cost_household_region.csv": dashboard("cost_household_region.csv"),
           "cost_household_items.csv": dashboard("cost_household_items.csv")}
    assert raw["cost_household_by_round.csv"]["interv_mean"].notna().all()  # the dashboard gives every mean
    hidden = small_cells.rounds_with_hidden_items(raw["cost_household_items.csv"])
    assert "R02" in hidden  # the school meals of the 2019 Annual, with one recipient
    means = ["interv_mean", "capacity_mean", "total_mean"]
    built = pd.read_csv(tools.DATA / "cost_household_by_round.csv", dtype={"round_id": str})
    assert built.loc[built["round_id"].isin(hidden), means].isna().all().all()
    table = tools._table
    monkeypatch.setattr(tools, "_table", lambda name: raw[name] if name in raw else table(name))
    t, _ = rows(tools.get_household_costs, view="by_round")
    assert t.loc[t["round_id"].isin(hidden), means].isna().all().all()
    assert t.loc[~t["round_id"].isin(hidden), "interv_mean"].notna().all()


def test_describe_variable_hides_the_mean_of_a_cost_variable_in_such_a_round(rows, monkeypatch):
    hidden_rounds = sorted(small_cells.rounds_with_hidden_items(tools._table("cost_household_items.csv")))
    if not hidden_rounds:
        pytest.skip("no hidden cost by intervention in these tables")
    var = tools._table("cost_variables.csv")["variable"].iloc[0]
    other = sorted(set(tools._table("rounds.csv")["round_id"]) - set(hidden_rounds))[0]
    fake = {"variables.csv": pd.DataFrame({"variable": [var], "family": ["Costs"], "label": ["Cost"], "kind": ["numeric"],
                                           "value_labels": [""]}),
            "variable_numeric.csv": pd.DataFrame({"variable": [var, var], "round_id": [hidden_rounds[0], other],
                                                  "answered": [500, 500], "mean": [1234.0, 5678.0], "p10": [0, 0],
                                                  "median": [0, 0], "p90": [0, 0]}),
            "variable_coverage.csv": pd.DataFrame({"variable": [var], "round_id": [other], "pct": [100.0]})}
    table = tools._table
    monkeypatch.setattr(tools, "_table", lambda name: fake[name] if name in fake else table(name))
    t, text = rows(tools.describe_variable, variable=var)
    means = t.set_index("round_id")["mean"]
    assert pd.isna(means[hidden_rounds[0]]) and means[other] == 5678.0
    assert "1234" not in text and tools.HIDDEN_ROUND_MEANS in tools.RESULTS[text.split()[1]]["cautions"]
