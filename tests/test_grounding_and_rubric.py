"""The design taken from IFPRI's RIAPA-AI: the automatic check of the answer's figures, the indicator profile that
does the arithmetic, the trace of each answer, and the expert grading against the model alone."""
import math

import pandas as pd
import pytest
import run_evals
import score_rubric
from scripted_model import ScriptedClient
from webutil import scripted, signed_in, sse

import ask
from wfp_agent import grounding, tools
from wfp_agent.agent import Answer, WfpAgent

SRC = ["result_id: R1\nround_id,as_merged,households\nR10,5.80,1747\nR01,21.16,3979",
       "The merged file has 17,255 households; 1.25 billion XAF."]


# ---- The check of the figures -------------------------------------------------------------------------------

@pytest.mark.parametrize("answer", [
    "En 2023 Annual (R10), 5,8 % des ménages ; 21,2 % en R01 (3 979 ménages).",
    "Emergency coping: 5.8% against 21.16% in 2018; 17,255 households; 1,25 milliard de XAF.",
    "17 255 ménages, 1.25 billion XAF, 21 % en 2018.",
])
def test_figures_from_the_tools_are_found(answer):
    g = grounding.check(answer, SRC)
    assert g["ok"] and g["checked"] >= 3, g


def test_an_invented_or_recomputed_figure_is_reported():
    g = grounding.check("Une baisse de 15,4 points, à 5,8 %, et 42.0 % ailleurs.", SRC)
    assert g["unverified"] == ["15,4", "42.0"] and not g["ok"]


def test_the_precision_written_is_the_precision_checked():
    # 21.16 rounds to 21.2, not to 21.3; 5.80 is 5.8 but not 5.85.
    assert grounding.check("21.2", SRC)["ok"] and not grounding.check("21.3", SRC)["ok"]
    assert not grounding.check("5.85", SRC)["ok"]


@pytest.mark.parametrize("answer", ["R10, v9, LhCSIStress1, q09", "3 régions sur 12", "en 2023 et 2026", "le 2026-11-11"])
def test_names_small_counts_years_and_dates_are_not_checked(answer):
    assert grounding.check(answer, [])["checked"] == 0


def check(answer, *sources):
    return grounding.check(answer, list(sources))


def csv_source(*values):
    return "result_id: R1\nvalue\n" + "\n".join(str(v) for v in values)


@pytest.mark.parametrize("answer, source, ok", [
    # Letters after a number end it; M, bn and k scale it, with or without a space.
    ("45.9pp", csv_source("45.90"), True),
    ("45.9pp", csv_source("45.00"), False),
    ("2.5M", csv_source(2500000), True),
    ("2.5 M XAF", csv_source(2500000), True),
    ("1.2bn", csv_source(1200000000), True),
    ("1.2 bn", csv_source(1200000000), True),
    ("3k", csv_source(3000), True),
    ("3k", csv_source(3), False),
])
def test_a_decimal_ends_before_letters_and_scales(answer, source, ok):
    assert check(answer, source)["ok"] is ok


def test_a_group_of_thousands_starts_with_one_to_three_digits():
    assert check("En 2022 312 décès", csv_source(312))["ok"]
    assert not check("En 2022 312 décès", csv_source(2022312))["ok"]
    for written in ("1 234", "1 234", "1,234"):
        assert check(f"{written} ménages", csv_source(1234))["ok"], written
    assert check("12 345 678 XAF", csv_source(12345678))["ok"]


@pytest.mark.parametrize("answer, source, ok", [
    ("12,000", csv_source(12000), True),  # thousands first
    ("4.000", csv_source(4000), True),
    ("12,000", csv_source("12.00"), False),  # the decimal reading needs a source with 3 decimals
    ("4.000", csv_source("4.00"), False),
    ("12,000", "The ratio is 12.000.", True),
    ("4.000", "The ratio is 4.000.", True),
])
def test_an_ambiguous_number_is_read_as_thousands_first(answer, source, ok):
    assert check(answer, source)["ok"] is ok


def test_a_grouped_number_of_a_source_is_not_split():
    g = check("17 and 255 households", "The merged file has 17,255 households.")
    assert g["unverified"] == ["17", "255"]
    # The cells of a table are still read one by one.
    assert check("17 and 255 households", "result_id: R1\na,b\n17,255")["ok"]


@pytest.mark.parametrize("answer, checked, skipped", [
    ("3 régions sur 12", 0, 2),
    ("5 ménages", 1, 0),
    ("12 %", 1, 0),
    ("7 deaths and 4 cas", 2, 0),
    ("en 2015", 0, 1),
    ("2015 cases", 1, 0),
    ("2 010 ménages", 1, 0),
    ("2,015 cases", 1, 0),
    ("2010 households", 1, 0),
    ("2010 %", 1, 0),
])
def test_small_numbers_and_years_are_checked_when_they_count_something(answer, checked, skipped):
    g = check(answer)
    assert (g["checked"], g["skipped"]) == (checked, skipped), g


@pytest.mark.parametrize("answer, ok", [
    ("a fall of -3.2 points", True),
    ("a fall of −3.2 points", True),
    ("a fall of 3.2 points", True),  # without a sign: by absolute value
    ("+3.2 points", False),
    ("from 2019-2023", True),
])
def test_a_written_negative_must_match_a_negative_source(answer, ok):
    assert check(answer, csv_source("-3.20"))["ok"] is ok


def test_a_negative_does_not_match_a_positive_source():
    g = check("-3.2", csv_source("3.20"))
    assert g["unverified"] == ["-3.2"]


@pytest.mark.parametrize("answer, source, ok", [
    ("45 %", "result_id: R1\nregion,households\nLac,45", False),  # a count is not a percentage
    ("45 %", "result_id: R1\nregion,pct\nLac,45", True),  # a share column
    ("45 %", csv_source("45.20"), True),  # a value written with decimals
    ("65 %", csv_source("0.645"), True),  # a fraction
    ("45 households", "result_id: R1\nregion,households\nLac,45", True),
])
def test_a_percentage_is_compared_with_values_that_can_be_percentages(answer, source, ok):
    assert check(answer, source)["ok"] is ok


def test_the_number_of_figures_not_checked_is_reported():
    g = check("In 2023, 3 regions had 45.2 %.", csv_source("45.20"))
    assert g == {"checked": 1, "skipped": 2, "verified": ["45.2"], "unverified": [], "from_question": [], "unit_mismatch": [], "unit_unchecked": 1,
                 "direction_mismatch": [], "from_documents": [], "documents_checked": 0, "ok": True}


def test_the_command_line_says_how_many_figures_were_not_checked(capsys):
    ask.show(Answer("x", grounding=check("In 2023, 3 regions had 45.2 %.", csv_source("45.20"))), sources=False)
    assert "All 1 figures checked were found in the tool results. 2 not checked" in capsys.readouterr().out
    ask.show(Answer("x", grounding=grounding.check("17,255 households", [], unchecked=["17,255"])), sources=False)
    assert "Found only in the question, an earlier answer or the instructions" in capsys.readouterr().out


def test_the_agent_reports_the_check_with_its_answer():
    value = tools.RESULTS[tools.get_indicator.call({"indicator": "fcs_pb", "rounds": "R10"}).split()[1]]["rows"]["as_merged"].iloc[0]
    tools.begin_question()
    written = f"{value:.1f}".replace(".", ",")
    assert not grounding.check("987,6", [tools.get_indicator.call({"indicator": "fcs_pb"})])["ok"]
    tools.begin_question()
    agent = WfpAgent(client=ScriptedClient([[("get_indicator", {"indicator": "fcs_pb", "rounds": "R10"})]],
                                           f"{written} % des ménages, contre 987,6 % ailleurs."))
    a = agent.ask("FCS ?")
    assert a.grounding == {"checked": 2, "skipped": 0, "verified": [written], "unverified": ["987,6"], "from_question": [], "unit_mismatch": [],
                           "unit_unchecked": 0, "direction_mismatch": [], "from_documents": [], "documents_checked": 0,
                           "ok": False}
    assert a.tool_outputs and a.tool_outputs[0].startswith("result_id:")
    assert a.provenance["model"] and a.provenance["data"]["merged_file"]


def test_a_figure_repeated_from_an_earlier_answer_is_reported_apart():
    """Earlier turns are not sources: a follow-up that repeats a figure without calling the tool again is flagged."""
    n = int(tools._table("rounds.csv").set_index("round_id").loc["R01", "final_rows"])
    agent = WfpAgent(client=ScriptedClient([[("list_rounds", {})]], f"Il y a {n} ménages en R01."))
    first = agent.ask("Combien ?")
    assert first.grounding["ok"] and first.grounding["checked"] == 1
    agent.client.script, agent.client.answer = [], f"Oui, {n} ménages."
    g = agent.ask("Tu confirmes ?").grounding
    assert not g["ok"] and g["from_question"] == [str(n)] and g["unverified"] == []


def test_the_instructions_and_the_question_are_not_sources():
    g = grounding.check("17,255 households and 4321 cases.", ["result_id: R1\nx\n1"], unchecked=["How many of 4321 cases?", "17,255 households"])
    assert g["from_question"] == ["17,255", "4321"] and not g["ok"]


def test_the_web_answer_carries_the_check_and_the_trace(tmp_path):
    c = signed_in(tmp_path, scripted([[("get_merge_status", {})]]))
    last = sse(c.post("/api/chat/stream", json={"question": "merge?"}))[-1]
    assert last["grounding"]["ok"] and last["provenance"]["agent_version"] and last["tool_outputs"]


# ---- The indicator profile ----------------------------------------------------------------------------------

def test_the_profile_computes_the_changes_within_a_series(rows):
    df, text = rows(tools.profile_indicator, indicator="fcs_pb")
    assert list(df.columns[:6]) == ["round_id", "round", "series", "value", "previous_round", "change_since_previous"]
    order = tools._table("rounds.csv")["round_id"].tolist()
    assert df["round_id"].tolist() == [r for r in order if r in set(df["round_id"])]
    for _, r in df.dropna(subset=["previous_round"]).iterrows():
        prev = df.set_index("round_id").loc[r["previous_round"]]
        assert prev["series"] == r["series"]
        assert math.isclose(r["change_since_previous"], round(r["value"] - prev["value"], 2), abs_tol=0.011)
    assert "Improved most:" in text and "Worsened most:" in text


def test_the_profile_names_winners_by_the_worse_end(rows):
    # For a share where high is worse, every region named as improved fell.
    _, text = rows(tools.profile_indicator, indicator="fcs_pb")
    for line in text.splitlines():
        if "Improved most:" in line:
            improved = line.split("Improved most:")[1].split("Worsened most:")[0]
            assert "(+" not in improved, line


def test_the_profile_refuses_an_unknown_indicator():
    assert tools.profile_indicator.call({"indicator": "nope"}).startswith("Unknown indicator")


# ---- The expert grading -------------------------------------------------------------------------------------

def test_clopper_pearson_matches_the_riapa_paper():
    # 76 of 76 ready gives the 95.3 to 100% interval reported for RIAPA-AI.
    lo, hi = score_rubric.clopper_pearson(76, 76)
    assert round(100 * lo, 1) == 95.3 and hi == 1.0
    lo, hi = score_rubric.clopper_pearson(56, 60)
    assert round(100 * lo, 1) == 83.8 and round(100 * hi, 1) == 98.2


def test_mcnemar_exact_matches_the_riapa_paper():
    # 4 discordant pairs, all one way: p = 0.125.
    assert score_rubric.mcnemar_exact(4, 0) == 0.125 and score_rubric.mcnemar_exact(0, 0) == 1.0


def test_the_sheet_is_blind_and_the_scores_come_back(tmp_path):
    rows = [{"id": f"q{i}", "topic": "t", "question": "?", "agent_answer": f"agent {i}", "baseline_answer": f"plain {i}"}
            for i in range(6)]
    fs, fk = run_evals.write_sheet(rows, tmp_path, "x")
    sheet = pd.read_csv(fs, encoding="utf-8-sig", dtype=str)
    assert "system" not in sheet.columns and len(sheet) == 12
    key = pd.read_csv(fk, dtype=str).set_index("item")["system"]
    sheet["correctness"] = [("1" if key[i] == "agent" else "0") for i in sheet["item"]]
    sheet["depth"] = [("1" if key[i] == "agent" else "0,5") for i in sheet["item"]]
    sheet["objectivity"] = "1"
    sheet.to_csv(fs, index=False, encoding="utf-8-sig")
    out = score_rubric.score(score_rubric.read(fs, fk)).set_index(["dimension", "system"])
    assert out.loc[("correctness", "agent"), "ready_pct"] == 100 and out.loc[("correctness", "baseline"), "ready_pct"] == 0
    assert out.loc[("correctness", "agent vs baseline"), "mcnemar_p"] == round(2 * 0.5 ** 6, 4)
    assert out.loc[("objectivity", "agent vs baseline"), "wilcoxon_p"] == 1.0


def test_a_score_outside_the_scale_is_refused(tmp_path):
    fs, fk = run_evals.write_sheet([{"id": "q1", "topic": "t", "question": "?", "agent_answer": "a"}], tmp_path, "y")
    sheet = pd.read_csv(fs, encoding="utf-8-sig", dtype=str).assign(correctness="0.7")
    sheet.to_csv(fs, index=False, encoding="utf-8-sig")
    with pytest.raises(ValueError, match="1, 0.5, 0"):
        score_rubric.read(fs, fk)


def test_every_eval_question_has_a_topic():
    q = pd.read_csv(run_evals.HERE / "questions.csv", dtype=str).fillna("")
    assert (q["topic"] != "").all() and q["id"].is_unique
    assert {"objectivity", "depth"} <= set(q["topic"])
