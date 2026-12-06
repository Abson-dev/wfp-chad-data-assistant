"""A hidden cell must not come back by difference from its group's total (provisional rule, wfp_agent/small_cells.py).

The figure for all surveyed households is the unweighted mean over every household of the round, small regions
included (prepare_app_data.R), and the households of each region were shown. With one regional cell hidden, the total,
the other cells and the counts give it back. The tests below build, on invented and internally consistent tables, two
versions of the data that differ only in the hidden cells. Without the rule, the tools' outputs differ and the hidden
cell is rebuilt exactly; with it, every tool that serves these tables returns the same thing for both, so nothing the
tools return determines the hidden cell.
"""
import re

import pandas as pd
import pytest

from wfp_agent import small_cells, tools

# Region: households (or households answering), and the cell of the two versions of the data (small, next smallest).
SHOWN = {"Barh-El-Gazel": 151, "Batha": 184, "Kanem": 308, "Lac": 132, "Ouaddaï": 289}
VALUES = {"Barh-El-Gazel": 41.0, "Batha": 37.5, "Kanem": 52.25, "Lac": 47.0, "Ouaddaï": 33.0}
SMALL, NEXT = "Ennedi Est", "Guéra"
N_SMALL, N_NEXT = 20, 60
# n_small * small + n_next * next is the same in both versions: the totals are the same.
WORLDS = {"one": {SMALL: 40.0, NEXT: 50.0}, "two": {SMALL: 55.0, NEXT: 45.0}}


def _strip(out: str) -> str:
    """A tool's output without its result id, which counts the results of the question."""
    return re.sub(r"^result_id: R\d+\n", "", out)


def _serve(monkeypatch, tables: dict[str, pd.DataFrame]) -> None:
    table = tools._table
    monkeypatch.setattr(tools, "_table", lambda name: tables[name] if name in tables else table(name))


def _outputs(monkeypatch, tables, calls) -> list[str]:
    _serve(monkeypatch, tables)
    out = []
    for tool, args in calls:
        tools.begin_question()
        out.append(_strip(tool.call(args)))
    return out


# ---- Indicators by region -----------------------------------------------------------------------------------------

def indicator_table(world: str) -> pd.DataFrame:
    """indicators.csv as the build wrote it before the rule: the small region blank but with its households."""
    cells = {**VALUES, **WORLDS[world]}
    n = {**SHOWN, SMALL: N_SMALL, NEXT: N_NEXT}
    rows = []
    for rid, rnd, series, shift in (("R09", "2023 PDM", "Lean season", 3.0), ("R10", "2023 Annual", "Post-harvest", 0.0)):
        national = round(sum(n[g] * (cells[g] + shift) for g in n) / sum(n.values()), 2)
        rows.append([rid, rnd, series, "national", "All surveyed households", national, sum(n.values()), False])
        for g in n:
            small = n[g] < 30
            rows.append([rid, rnd, series, "region", g, None if small else cells[g] + shift, n[g], small])
    t = pd.DataFrame(rows, columns=["round_id", "round", "series", "breakdown", "group", "as_merged", "households", "suppressed"])
    return t.assign(indicator="fcs_pb", with_corrections=t["as_merged"], flagged=False, flag_reason=None, fixed_by_correction=None)


def two_indicator_table(world: str) -> pd.DataFrame:
    """Two indicators, for relate_indicators."""
    t = indicator_table(world)
    other = t.assign(indicator="rcsi_mean", as_merged=t["as_merged"] / 4 + 3, with_corrections=t["as_merged"] / 4 + 3)
    return pd.concat([t, other], ignore_index=True)


INDICATOR_CALLS = [
    (tools.get_indicator, {"indicator": "fcs_pb", "breakdown": "region"}),
    (tools.get_indicator, {"indicator": "fcs_pb", "breakdown": "national"}),
    (tools.rank_regions, {"indicator": "fcs_pb", "round_id": "R10"}),
    (tools.compare_rounds, {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10", "breakdown": "region"}),
    (tools.compare_rounds, {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"}),
    (tools.profile_indicator, {"indicator": "fcs_pb"}),
    (tools.relate_indicators, {"indicator_x": "fcs_pb", "indicator_y": "rcsi_mean", "round_id": "R10"}),
]


def rebuild_small_cell(t: pd.DataFrame, rid: str = "R10") -> float:
    """The small region's value worked out by difference from what get_indicator shows (without the rule)."""
    r = t[t["round_id"] == rid]
    nat = r[r["breakdown"] == "national"].iloc[0]
    reg = r[(r["breakdown"] == "region") & r["as_merged"].notna()]
    hidden = r[(r["breakdown"] == "region") & r["as_merged"].isna()]
    assert len(hidden) == 1, "the difference needs exactly one hidden cell"
    rest = (reg["households"] * reg["as_merged"]).sum()
    return float((nat["households"] * nat["as_merged"] - rest) / hidden["households"].iloc[0])


def test_without_the_rule_a_lone_hidden_region_comes_back_by_difference(rows, monkeypatch):
    monkeypatch.setattr(small_cells, "complementary_on", lambda: False)
    for world, cells in WORLDS.items():
        _serve(monkeypatch, {"indicators.csv": indicator_table(world)})
        t, _ = rows(tools.get_indicator, indicator="fcs_pb", breakdown="region")
        nat, _ = rows(tools.get_indicator, indicator="fcs_pb", breakdown="national")
        both = pd.concat([t.assign(breakdown="region"), nat.assign(breakdown="national")])
        assert rebuild_small_cell(both) == pytest.approx(cells[SMALL], abs=0.5)  # within the rounding of the figures
    one = _outputs(monkeypatch, {"indicators.csv": two_indicator_table("one")}, INDICATOR_CALLS)
    two = _outputs(monkeypatch, {"indicators.csv": two_indicator_table("two")}, INDICATOR_CALLS)
    assert one != two  # the tools tell the two versions apart


def test_with_the_rule_no_indicator_tool_tells_the_hidden_cells_apart(monkeypatch):
    one = _outputs(monkeypatch, {"indicators.csv": two_indicator_table("one")}, INDICATOR_CALLS)
    two = _outputs(monkeypatch, {"indicators.csv": two_indicator_table("two")}, INDICATOR_CALLS)
    assert one == two
    assert f",{N_NEXT}," not in one[0] and f",{N_SMALL}," not in one[0]  # no count of a hidden region


def test_the_hidden_regions_have_no_values_and_no_counts(rows, monkeypatch):
    _serve(monkeypatch, {"indicators.csv": indicator_table("one")})
    t, text = rows(tools.get_indicator, indicator="fcs_pb", breakdown="region")
    hidden = t[t["suppressed"]]
    assert set(hidden["group"]) == {SMALL, NEXT} and (hidden.groupby("round_id").size() == 2).all()
    assert hidden[["as_merged", "with_corrections", "households"]].isna().all().all()
    assert tools.HIDDEN_WITH in tools.RESULTS[text.split()[1]]["cautions"]
    ranked, text = rows(tools.rank_regions, indicator="fcs_pb", round_id="R10")
    assert set(ranked["region"]) == set(SHOWN) and "2 region(s) hidden" in text


def test_the_pair_is_bounded_no_tighter_than_the_scale(monkeypatch):
    """What the tools give about the two hidden cells: their households together, and their value together. Over the
    counts that fit, the small region's value can still be anywhere in a wide range."""
    _serve(monkeypatch, {"indicators.csv": indicator_table("one")})
    t = small_cells.protect_complements("indicators.csv", tools._table("indicators.csv"))
    r = t[t["round_id"] == "R10"]
    nat = r[r["breakdown"] == "national"].iloc[0]
    shown = r[(r["breakdown"] == "region") & ~r["suppressed"]]
    pair_n = nat["households"] - shown["households"].sum()
    pair_sum = nat["households"] * nat["as_merged"] - (shown["households"] * shown["as_merged"]).sum()
    low, high = 100.0, 0.0
    for n_small in range(1, 30):  # the small region is under the threshold, the other at or above it
        n_next = pair_n - n_small
        if n_next < 30 or n_next > shown["households"].min():
            continue
        lo, hi = max(0.0, (pair_sum - 100 * n_next) / n_small), min(100.0, pair_sum / n_small)
        if lo <= hi:
            low, high = min(low, lo), max(high, hi)
    assert high - low > 50  # anything from well under to well over the shown values


# ---- Assistance by region -------------------------------------------------------------------------------------------

def assistance_tables(world: str) -> dict[str, pd.DataFrame]:
    yes = {"one": {SMALL: 8, NEXT: 30}, "two": {SMALL: 11, NEXT: 27}}[world]
    answered = {**SHOWN, SMALL: N_SMALL, NEXT: N_NEXT}
    shown_yes = {g: round(VALUES[g] / 100 * n) for g, n in SHOWN.items()}
    all_yes = {**shown_yes, **yes}
    reg = pd.DataFrame([{"round_id": "R10", "region": g, "variable": "Cantine", "answered": n,
                         "yes_pct": None if n < 30 else round(100 * all_yes[g] / n, 1)} for g, n in answered.items()])
    total, n = sum(all_yes.values()), sum(answered.values())
    nat = pd.DataFrame([{"round_id": "R10", "variable": "Cantine", "yes": total, "no": n - total, "dont_know": 0, "answered": n,
                         "households": n, "yes_pct": round(100 * total / n, 1), "answered_pct": 100.0}])
    return {"assistance_by_region.csv": reg, "assistance_by_round.csv": nat}


ASSISTANCE_CALLS = [(tools.get_assistance, {"variable": "Cantine", "breakdown": "region"}),
                    (tools.get_assistance, {"variable": "Cantine", "breakdown": "national"})]


def test_assistance_without_and_with_the_rule(rows, monkeypatch):
    monkeypatch.setattr(small_cells, "complementary_on", lambda: False)
    _serve(monkeypatch, assistance_tables("one"))
    reg, _ = rows(tools.get_assistance, variable="Cantine", breakdown="region")
    nat, _ = rows(tools.get_assistance, variable="Cantine", breakdown="national")
    shown = reg[reg["yes_pct"].notna()]
    rebuilt = nat["yes"].iloc[0] - (shown["yes_pct"] * shown["answered"] / 100).round().sum()
    assert rebuilt == 8  # the small region's count answering yes, exactly
    monkeypatch.undo()
    one = _outputs(monkeypatch, assistance_tables("one"), ASSISTANCE_CALLS)
    two = _outputs(monkeypatch, assistance_tables("two"), ASSISTANCE_CALLS)
    assert one == two
    _serve(monkeypatch, assistance_tables("one"))
    reg, text = rows(tools.get_assistance, variable="Cantine", breakdown="region")
    hidden = reg[reg["suppressed"]]
    assert set(hidden["region"]) == {SMALL, NEXT} and hidden[["yes_pct", "answered"]].isna().all().all()
    assert tools.HIDDEN_WITH in tools.RESULTS[text.split()[1]]["cautions"]


# ---- Costs per household by region ----------------------------------------------------------------------------------

def cost_round() -> str:
    """A round with no hidden cost by intervention, where the round's cost means are shown."""
    hidden = small_cells.rounds_with_hidden_items(tools._table("cost_household_items.csv"))
    return next(r for r in tools._table("rounds.csv")["round_id"] if r not in hidden)


def cost_tables(world: str) -> dict[str, pd.DataFrame]:
    rid = cost_round()
    means = {"one": {SMALL: 100000, NEXT: 200000}, "two": {SMALL: 160000, NEXT: 180000}}[world]
    medians = {"one": {SMALL: 90000, NEXT: 150000}, "two": {SMALL: 120000, NEXT: 170000}}[world]
    n = {**SHOWN, SMALL: N_SMALL, NEXT: N_NEXT}
    cells = {**{g: 150000 + 1000 * i for i, g in enumerate(SHOWN)}, **means}
    reg = pd.DataFrame([{"round_id": rid, "region": g, "households": n[g], "total_mean": None if n[g] < 30 else cells[g],
                         "total_median": None if n[g] < 30 else ({**medians}.get(g, cells[g] - 9000)),
                         "community_mean": None if n[g] < 30 else cells[g] // 2, "interv_mean": None if n[g] < 30 else cells[g] // 3,
                         "suppressed": n[g] < 30} for g in n])
    nat = pd.DataFrame([{"round_id": rid, "households": sum(n.values()) + 40, "with_total": sum(n.values()),
                         "total_mean": round(sum(n[g] * cells[g] for g in n) / sum(n.values())), "total_median": 140000}])
    return {"cost_household_region.csv": reg, "cost_household_by_round.csv": nat}


COST_CALLS = [(tools.get_household_costs, {"view": "region"}), (tools.get_household_costs, {"view": "by_round"})]


def test_regional_costs_without_and_with_the_rule(rows, monkeypatch):
    monkeypatch.setattr(small_cells, "complementary_on", lambda: False)
    _serve(monkeypatch, cost_tables("one"))
    reg, _ = rows(tools.get_household_costs, view="region")
    nat, _ = rows(tools.get_household_costs, view="by_round")
    shown = reg[reg["total_mean"].notna()]
    small = reg[reg["total_mean"].isna()]
    rebuilt = (nat["with_total"].iloc[0] * nat["total_mean"].iloc[0] - (shown["households"] * shown["total_mean"]).sum()) / small["households"].iloc[0]
    assert rebuilt == pytest.approx(100000, abs=50)
    monkeypatch.undo()
    one = _outputs(monkeypatch, cost_tables("one"), COST_CALLS)
    two = _outputs(monkeypatch, cost_tables("two"), COST_CALLS)
    assert one == two
    _serve(monkeypatch, cost_tables("one"))
    reg, text = rows(tools.get_household_costs, view="region")
    hidden = reg[reg["suppressed"]]
    assert set(hidden["region"]) == {SMALL, NEXT} and hidden[["households", *small_cells.REGION_COSTS]].isna().all().all()
    assert tools.HIDDEN_WITH in tools.RESULTS[text.split()[1]]["cautions"]


# ---- Answer counts and code tables: a count under 5 next to the number answering ---------------------------------------

def value_tables(world: str) -> dict[str, pd.DataFrame]:
    small, other = {"one": (3, 10), "two": (4, 9)}[world]
    counts = {"1": 900, "2": small, "3": other}
    answered = sum(counts.values())
    vv = pd.DataFrame([{"variable": "HHHSex", "round_id": "R10", "value": v, "label": f"Code {v}", "households": None if h < 5 else h,
                        "answered": answered, "pct": None if h < 5 else round(100 * h / answered, 1), "suppressed": h < 5}
                       for v, h in counts.items()])
    raw_total = sum(counts.values())
    codes = pd.DataFrame([{"round_id": "R10", "variable": "HHHSex", "raw_code": 1.0, "raw_label": "Male", "merged_code": float(v),
                           "merged_label": f"Code {v}", "households": None if h < 5 else h, "raw_code_total": raw_total,
                           "merged_code_total": None if h < 5 else h, "pct_of_raw_code": None if h < 5 else round(100 * h / raw_total, 1),
                           "same_code": v == "1", "suppressed": h < 5} for v, h in counts.items()])
    return {"variable_values.csv": vv, "original_vs_merged_codes.csv": codes}


VALUE_CALLS = [(tools.describe_variable, {"variable": "HHHSex", "round_id": "R10"}),
               (tools.compare_original, {"variable": "HHHSex", "round_id": "R10"})]


def test_answer_counts_and_code_pairs_without_and_with_the_rule(rows, monkeypatch):
    monkeypatch.setattr(small_cells, "complementary_on", lambda: False)
    _serve(monkeypatch, value_tables("one"))
    t, _ = rows(tools.describe_variable, variable="HHHSex", round_id="R10")
    assert t["answered"].iloc[0] - t["households"].sum() == 3  # the hidden count, by difference
    codes, _ = rows(tools.compare_original, variable="HHHSex", round_id="R10")
    first = codes.dropna(subset=["pct_of_raw_code"]).iloc[0]
    raw_total = round(first["households"] / first["pct_of_raw_code"] * 100)
    assert raw_total - codes["households"].sum() == 3
    monkeypatch.undo()
    one = _outputs(monkeypatch, value_tables("one"), VALUE_CALLS)
    two = _outputs(monkeypatch, value_tables("two"), VALUE_CALLS)
    assert one == two


# ---- The rule itself --------------------------------------------------------------------------------------------------

def test_the_next_smallest_cell_is_chosen_with_ties_by_name():
    t = pd.DataFrame({"g": ["k"] * 4, "name": ["d", "c", "b", "a"], "n": [10, 50, 40, 40], "v": [None, 1.0, 2.0, 3.0]})
    extra, orphans = small_cells.complement(t, ["g"], "n", t["n"] < 30, ["v"], "name")
    assert t.loc[extra, "name"].tolist() == ["a"] and orphans.empty
    # Two hidden cells already: nothing more. A cell without a value is never the complement.
    extra, _ = small_cells.complement(t, ["g"], "n", t["n"] < 45, ["v"], "name")
    assert not extra.any()
    t2 = t.assign(v=[None, 1.0, None, None])
    extra, _ = small_cells.complement(t2, ["g"], "n", t2["n"] < 30, ["v"], "name")
    assert t2.loc[extra, "name"].tolist() == ["c"]


def test_a_total_equal_to_a_lone_hidden_cell_is_hidden():
    t = indicator_table("one")
    t.loc[(t["breakdown"] == "region") & (t["group"] != SMALL), ["as_merged", "with_corrections"]] = None
    out = small_cells.hide_regional_indicators(t)
    nat = out[out["breakdown"] == "national"]
    assert nat["as_merged"].isna().all() and nat["suppressed"].all()
    tables = assistance_tables("one")
    reg = tables["assistance_by_region.csv"]
    reg.loc[reg["region"] != SMALL, "yes_pct"] = None
    reg.loc[reg["region"] != SMALL, "answered"] = 0
    nat = small_cells.hide_national_assistance(tables["assistance_by_round.csv"], reg)
    assert nat[["yes", "yes_pct"]].isna().all().all()


def test_the_rule_is_idempotent_and_can_be_switched_off(monkeypatch):
    for name, t in [("indicators.csv", indicator_table("one")), *assistance_tables("one").items(), *cost_tables("one").items(),
                    *value_tables("one").items()]:
        parts = {"assistance_by_round.csv": assistance_tables("one")["assistance_by_region.csv"],
                 "cost_household_by_round.csv": cost_tables("one")["cost_household_region.csv"]}.get(name)
        once = small_cells.protect_complements(name, t, parts)
        twice = small_cells.protect_complements(name, once, parts)
        pd.testing.assert_frame_equal(once, twice, check_dtype=False)
        assert small_cells.protect_complements(name, t, parts, on=False) is t
    assert small_cells.protect_complements("cost_ledger.csv", t) is t
    monkeypatch.setattr(small_cells, "LIMITS_FILE", small_cells.LIMITS_FILE.parent / "no_such_limits.json")
    assert small_cells.complementary_on()  # on unless limits.json turns it off
    assert tools.LIMITS["complementary_hiding"] is True


def test_the_build_applies_the_rule():
    """The tables built from the invented dashboard: its small region is hidden with one more in every round, and
    neither has a count."""
    t = pd.read_csv(tools.DATA / "indicators.csv", dtype={"round_id": str})
    reg = t[(t["breakdown"] == "region") & t["as_merged"].notna() | (t["breakdown"] == "region") & t["suppressed"]]
    hidden = reg[reg["suppressed"]]
    if hidden.empty:
        pytest.skip("no hidden regional cell in these tables")
    # Each indicator and round with regional values has two hidden cells at least (one alone would be a total's).
    asked = reg[reg["as_merged"].notna()].groupby(["indicator", "round_id"]).size().index
    per_cell = hidden.groupby(["indicator", "round_id"]).size().reindex(asked, fill_value=0)
    assert (per_cell >= 2).all() and hidden["households"].isna().all()
    costs = pd.read_csv(tools.DATA / "cost_household_region.csv", dtype={"round_id": str})
    hidden = costs[costs["suppressed"]]
    assert (hidden.groupby("round_id").size() >= 2).all() and hidden["households"].isna().all()


# ---- compare_original and the means of cost variables -----------------------------------------------------------------

def test_compare_original_hides_the_mean_of_a_cost_variable_in_a_round_with_a_hidden_cost(rows, monkeypatch):
    hidden_rounds = sorted(small_cells.rounds_with_hidden_items(tools._table("cost_household_items.csv")))
    if not hidden_rounds:
        pytest.skip("no hidden cost by intervention in these tables")
    var = tools._table("cost_variables.csv")["variable"].iloc[0]
    other = sorted(set(tools._table("rounds.csv")["round_id"]) - set(hidden_rounds))[0]
    ov = pd.DataFrame([{"round_id": r, "variable": var, "family": "Costs", "raw_column": var, "raw_answered": 500,
                        "merged_answered": 500, "raw_mean": m, "merged_mean": m, "raw_median": 0, "merged_median": 0,
                        "pct_same": 100.0, "status": "Identical"} for r, m in ((hidden_rounds[0], 1234.0), (other, 5678.0))])
    _serve(monkeypatch, {"original_vs_merged.csv": ov})
    t, text = rows(tools.compare_original, variable=var)
    means = t.set_index("round_id")
    assert means.loc[hidden_rounds[0], ["raw_mean", "merged_mean"]].isna().all()
    assert means.loc[other, "merged_mean"] == 5678.0 and "1234" not in text
    assert tools.HIDDEN_ROUND_MEANS in tools.RESULTS[text.split()[1]]["cautions"]
