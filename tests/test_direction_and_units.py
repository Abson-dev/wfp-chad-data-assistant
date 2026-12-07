"""The figure check beyond the numbers: the direction of a stated change and the unit of a figure (grounding.py), the
one correction the model is asked for, and how the check shows in the command line, the web app and the eval report."""
import compute_expected as cx
import pytest
import run_evals
from webutil import scripted, signed_in, sse

import ask
from wfp_agent import grounding, llm, tools
from wfp_agent.agent import Answer, WfpAgent


def directions(text):
    return grounding.direction_mismatches(text)


# ---- Direction ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("sentence", [
    "Poor or borderline food consumption rose from 45.2% in the 2022 Annual to 38.1% in the 2023 Annual.",
    "Emergency coping fell from 5.8% to 21.2%.",
    "The mean rCSI increased from 12.4 to 10.1 between the two PDMs.",
    "It went down from 1,747 households to 1,800 households.",
    "It rose from 30.5% to 30.5%.",  # equal figures: no rise
    "La part est passée de 45,2 % à 38,1 %, en hausse.",  # decimal commas
    "Le rCSI a progressé, de 12,4 en 2022 à 10,1 en 2023.",
    "La part a diminué : elle est passée de 21,2 % à 25,8 %, en baisse.",
    "The share dropped, 21.2% → 25.8%.",
    "The gap went up from -1.2 to -3.5 points.",  # signed figures
    "- **Annual**: emergency coping declined from 5.8% (R01) to 21.2% (R10).",
])
def test_a_direction_word_that_contradicts_its_figures_is_reported(sentence):
    found = directions(sentence)
    assert len(found) == 1 and found[0]["sentence"] == sentence.strip()
    assert found[0]["says"] in ("rise", "fall") and found[0]["from"] and found[0]["to"]


@pytest.mark.parametrize("sentence", [
    "Poor or borderline food consumption fell from 45.2% in the 2022 Annual to 38.1% in the 2023 Annual.",
    "Emergency coping rose from 5.8% to 21.2%.",
    "La part est passée de 38,1 % à 45,2 %, en hausse.",
    "Le rCSI a reculé, de 12,4 en 2022 à 10,1 en 2023.",
    "The gap went up from -3.5 to -1.2 points.",
    "It went up, 21.2% → 25.8%.",
])
def test_a_direction_word_that_agrees_with_its_figures_is_not_reported(sentence):
    assert directions(sentence) == []


@pytest.mark.parametrize("sentence", [
    "The share went from 45.2% to 38.1%.",  # no direction word
    "Shares ranged from 45.2% to 38.1% across regions.",
    "It rose from 45.2% to 38.1% and then to 30.3%.",  # three figures
    "Emergency coping rose from 30.5% (1,747 households) to 25.1%.",
    "It rose in Lac and went from 30.5% to 25.1% in Kanem.",  # the word is in another clause
    "Poor consumption rose in Lac, while in Kanem it went from 30.5% to 25.1%.",
    "It did not rise from 30.5% to 25.1%.",  # negation
    "It rose then fell, from 30.5% to 25.1%.",  # both directions
    "La part est en baisse de 3,2 % à 41,8 %.",  # "de" may mean "by"
    "Il a diminué de 45,2 % en 2022 à 48,1 % en 2023.",
    "It fell by 5.2 points, from 30.5% to 35.7%.",  # a relative claim with three figures
    "Le score a baissé de 3,5 points à 41,8 %.",
    "It rose from 45.2% to 1,747 households.",  # a percentage set against a count
    "It increased from 2022 to 2023.",  # years are not checked
    "It rose: from 3 to 5.",  # small whole numbers are not checked
    "| R08 | rose | 45.2 → 38.1 |",  # table rows are not read
])
def test_what_is_unclear_is_not_checked(sentence):
    assert directions(sentence) == []


def test_a_direction_mismatch_is_reported_even_when_the_figures_are_found():
    src = "result_id: R1\n# Poor food consumption (%). Unweighted.\nround_id,as_merged\nR08,45.20\nR10,38.10"
    g = grounding.check("It rose from 45.2% in the 2022 Annual to 38.1% in the 2023 Annual.", [src])
    assert g["unverified"] == [] and g["unit_mismatch"] == [] and not g["ok"]
    assert g["direction_mismatch"][0]["from"] == "45.2" and g["direction_mismatch"][0]["to"] == "38.1"
    assert grounding.check("It fell from 45.2% in the 2022 Annual to 38.1% in the 2023 Annual.", [src])["ok"]


def test_a_figure_not_found_is_unverified_and_its_direction_still_checked():
    g = grounding.check("It rose from 45.2% to 38.1%.", ["result_id: R1\nvalue\n45.20"])
    assert g["unverified"] == ["38.1"] and len(g["direction_mismatch"]) == 1


# ---- Units ----------------------------------------------------------------------------------------------------

PCT_TABLE = "result_id: R1\n# Poor food consumption (%). Unweighted.\nround_id,as_merged,households\nR10,45.20,1747\nR09,45.00,312.00"


@pytest.mark.parametrize("answer, source, field, expected", [
    # A percentage found only in a column of counts (even written with decimals) is a unit mismatch.
    ("45 %", "result_id: R1\nregion,households\nLac,45.00", "unit_mismatch", ["45"]),
    ("312 %", PCT_TABLE, "unit_mismatch", ["312"]),
    ("3.2 points", "result_id: R1\nregion,recipients\nLac,3.20", "unit_mismatch", ["3.2"]),
    # A count found only among the percentages is a unit mismatch.
    ("45.2 households", PCT_TABLE, "unit_mismatch", ["45.2"]),
    ("45 ménages", "result_id: R1\nregion,yes_pct\nLac,45", "unit_mismatch", ["45"]),
    # Found with the right unit: nothing to report.
    ("45.2 %", PCT_TABLE, "unit_unchecked", 0),
    ("1,747 households", PCT_TABLE, "unit_unchecked", 0),
    ("45 %", "result_id: R1\nregion,yes_pct\nLac,45", "unit_unchecked", 0),
    # Found only among values whose unit the tables do not state: verified, unit not checked.
    ("45.2 %", "result_id: R1\nvalue\n45.20", "unit_unchecked", 1),
    ("1 747 ménages", "result_id: R1\nvalue\n1747", "unit_unchecked", 1),
])
def test_the_unit_of_a_figure_is_checked_against_the_source_columns(answer, source, field, expected):
    g = grounding.check(answer, [source])
    assert g[field] == expected, g
    assert g["ok"] is (field == "unit_unchecked")


def test_a_plain_number_matches_any_unit_and_a_missing_figure_is_not_a_unit_mismatch():
    assert grounding.check("312", [PCT_TABLE])["ok"]
    g = grounding.check("99.9 %", [PCT_TABLE])
    assert g["unverified"] == ["99.9"] and g["unit_mismatch"] == []


def test_the_indicator_tools_state_the_unit_above_their_tables():
    for out in (tools.compare_rounds.call({"indicator": "fcs_pb", "round_a": "R08", "round_b": "R10"}),
                tools.rank_regions.call({"indicator": "fcs_pb", "round_id": "R10"}),
                tools.get_indicator.call({"indicator": "fcs_pb", "rounds": "R10"})):
        assert "(%)" in out.splitlines()[1] or "(%)" in out.splitlines()[2], out[:200]
    value = tools.RESULTS["R3"]["rows"]["as_merged"].iloc[0]
    g = grounding.check(f"{value:.1f} %", list(tools.OUTPUTS))
    assert g["ok"] and g["unit_unchecked"] == 0


# ---- The correction asked of the model --------------------------------------------------------------------------

class Replies:
    """A provider that calls one tool, then gives the answers in turn: what the correction request receives is kept."""

    name, model = "scripted", "scripted"

    def __init__(self, *answers, tool=("get_indicator", {"indicator": "fcs_pb", "rounds": "R08,R10"})):
        self.answers, self.tool, self.seen = list(answers), tool, []

    def complete(self, system, messages, tools_, max_tokens, timeout):
        self.seen.append(messages)
        if not any(m["role"] == "tool" for m in messages):
            return llm.Result([], [llm.ToolCall("t1", *self.tool)], "tool_use")
        nxt = self.answers.pop(0)
        if isinstance(nxt, llm.Result):
            return nxt
        return llm.Result([nxt], [], "end_turn", {"input": 1, "output": 1, "cache_read": 0, "cache_write": 0})


def fcs(rid):
    t = tools._table("indicators.csv")
    v = t[(t["indicator"] == "fcs_pb") & (t["breakdown"] == "national") & (t["round_id"] == rid)]["as_merged"].iloc[0]
    return f"{v:.1f}"


def wrong_and_right():
    a, b = fcs("R08"), fcs("R10")
    up = float(b) > float(a)
    wrong = f"It {'fell' if up else 'rose'} from {a}% in the 2022 Annual to {b}% in the 2023 Annual."
    right = f"It {'rose' if up else 'fell'} from {a}% in the 2022 Annual to {b}% in the 2023 Annual."
    return wrong, right


def test_the_model_corrects_a_direction_mismatch_once():
    wrong, right = wrong_and_right()
    p = Replies(wrong, right)
    a = WfpAgent(provider=p).ask("Did it change?")
    assert a.text == right and a.grounding["ok"] and a.grounding["corrected"] is True
    request = p.seen[-1][-1]["content"]
    assert request.startswith("The automatic check of your answer") and "Call no tool" in request
    assert p.seen[-1][-2] == {"role": "assistant", "content": wrong}
    assert a.usage["input"] == 2  # the correction is counted
    # The conversation keeps the corrected answer only.
    agent = WfpAgent(provider=Replies(wrong, right))
    agent.ask("Did it change?")
    assert agent.history[-1]["content"] == right


def test_a_correction_that_is_not_a_plain_answer_keeps_the_first_answer_and_its_check():
    wrong, _ = wrong_and_right()
    a = WfpAgent(provider=Replies(wrong, llm.Result([], [llm.ToolCall("t2", "list_rounds", {})], "tool_use"))).ask("?")
    assert a.text == wrong and not a.grounding["ok"] and a.grounding["direction_mismatch"] and "corrected" not in a.grounding


def test_no_correction_is_asked_without_a_mismatch_or_without_a_model_call_left():
    _, right = wrong_and_right()
    p = Replies(right)
    assert WfpAgent(provider=p).ask("?").grounding["ok"] and len(p.seen) == 2
    wrong, right = wrong_and_right()
    p = Replies(wrong, right)
    a = WfpAgent(provider=p, max_iterations=2).ask("?")  # the tool round and the answer use both calls
    assert a.text == wrong and len(p.seen) == 2


def test_an_unverified_figure_alone_asks_no_correction():
    p = Replies("It was 987.6% in the 2023 Annual.")
    a = WfpAgent(provider=p).ask("?")
    assert a.grounding["unverified"] == ["987.6"] and len(p.seen) == 2


# ---- Where the check shows ------------------------------------------------------------------------------------------

def test_the_command_line_reports_direction_and_unit_mismatches(capsys):
    g = grounding.check("It rose from 45.2% to 38.1%. 1 %",["result_id: R1\n# x (%)\nvalue,households\n45.20,45\n38.10,1"])
    ask.show(Answer("x", grounding={**g, "corrected": True}), sources=False)
    out = capsys.readouterr().out
    assert "Direction contradicts the figures: the answer says it rose, but they go from 45.2 to 38.1" in out
    assert "only with another unit (a count written as a percentage, or the reverse): 1." in out and "rewritten once" in out


def test_the_web_answer_carries_the_direction_and_unit_checks(tmp_path):
    c = signed_in(tmp_path, scripted([[("list_rounds", {})]], "It rose from 45.2% to 38.1%."))
    last = sse(c.post("/api/chat/stream", json={"question": "trend?"}))[-1]
    g = last["grounding"]
    assert g["direction_mismatch"][0]["says"] == "rise" and g["unit_mismatch"] == [] and not g["ok"]


# ---- The eval report ------------------------------------------------------------------------------------------------

def test_a_direction_question_needs_the_right_word_and_no_mismatch():
    ok = {"direction_mismatch": []}
    assert run_evals.grade_direction("It fell from 47.2 to 46.6.", ok, -0.65) == (True, [])
    assert run_evals.grade_direction("Il a diminué.", ok, -0.65)[0]
    assert run_evals.grade_direction("It rose.", ok, -0.65) == (False, ["does not state the direction of the change"])
    bad = {"direction_mismatch": [{"sentence": "x"}]}
    assert run_evals.grade_direction("It fell.", bad, -0.65) == (False, ["a stated change contradicts its figures"])
    assert run_evals.grade_direction("anything", ok, None) == (None, [])


def test_the_report_counts_the_answers_with_a_mismatch():
    rows = [run_evals.check_counts({"checked": 3, "unverified": [], "direction_mismatch": [{}], "unit_mismatch": ["4"],
                                    "unit_unchecked": 2, "corrected": True}),
            run_evals.check_counts(None), {**run_evals.check_counts(None), "passed": None}]
    fc = run_evals.figure_check(rows)
    assert fc == {"answers": 2, "direction_mismatch": 1, "unit_mismatch": 1, "unit_not_checked": 2, "corrected": 1,
                  "from_documents": 0}
    assert run_evals.scripted_answer({}, [cx.Expected("a", value=47.2), cx.Expected("b", value=46.6)], {}, -0.6).startswith(
        "It fell from 47.2 to 46.6.")


def test_some_eval_questions_check_the_direction_of_a_change():
    import pandas as pd

    q = pd.read_csv(run_evals.HERE / "questions.csv", dtype=str).fillna("")
    assert (q["direction_from"].str.startswith("chg:") | (q["direction_from"] == "")).all()
    assert (q["direction_from"] != "").sum() >= 3 and (q.loc[q["direction_from"] != "", "kind"] == "exact").all()


def test_some_eval_questions_test_the_answer_rules():
    import pandas as pd

    q = pd.read_csv(run_evals.HERE / "questions.csv", dtype=str).fillna("").set_index("id")
    assert "recommend" in q.loc["q47", "must_contain"] and "I recommend" in q.loc["q47", "must_not_contain"]
    assert "not available" in q.loc["q48", "must_contain"]  # a figure the tools do not have
    assert "no confidence interval" in q.loc["q49", "must_contain"]  # the precision of a sample estimate
