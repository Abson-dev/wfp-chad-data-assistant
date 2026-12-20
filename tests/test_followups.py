"""Follow-up questions built by the server from an answer's tool calls (wfp_agent/followups.py), with no model call,
and how the web app returns and keeps them."""
import re
from types import SimpleNamespace as NS

import app as webapp
import pytest
from scripted_model import ScriptedClient, usage
from webutil import scripted, signed_in, sse

from wfp_agent import followups, tools
from wfp_agent.agent import WfpAgent

TOOL = {t.name: t for t in tools.TOOLS}


def after(question, *calls):
    """The follow-ups of an answer that made these tool calls."""
    tools.begin_question()
    for name, args in calls:
        TOOL[name].call(args)
    return followups.build(question, list(tools.TRACE), tools.RESULTS)


@pytest.mark.parametrize(("question", "lang"), [
    ("How did poor food consumption change in Lac?", "en"), ("Which regions are worst in 2023?", "en"),
    ("Comment a évolué la consommation alimentaire ?", "fr"), ("Quelles régions ont le plus souffert de chocs ?", "fr"),
    ("rCSI Lac", "en")])
def test_language_of_the_question(question, lang):
    assert followups.language(question) == lang


def test_after_a_national_trend_the_same_by_region():
    got = after("How did poor or borderline food consumption change?", ("get_indicator", {"indicator": "fcs_pb"}))
    label = followups._label("fcs_pb", "en")
    assert got == [f"Which regions had the highest {label} in the 2023 Annual?",
                   f"Compare {label} by region between the 2022 Annual and the 2023 Annual."]


def test_after_a_regional_ranking_the_trend_in_the_top_region():
    TOOL["rank_regions"].call({"indicator": "fcs_pb", "round_id": "R10"})
    top = tools.RESULTS["R1"]["rows"]["region"].iloc[0]
    got = after("Which regions are worst?", ("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"}))
    assert got[0] == f"How did {followups._label('fcs_pb', 'en')} change in {top} across the rounds?"
    # The previous round of the same series (post-harvest), never the lean-season round in between.
    assert "between the 2022 Annual and the 2023 Annual" in got[1]


def test_in_french_after_a_comparison_of_two_rounds():
    got = after("Comment a évolué le rCSI phase 3 entre les deux PDM ?",
                ("compare_rounds", {"indicator": "rcsi_p3", "round_a": "R07", "round_b": "R09"}))
    assert got[0] == "Comparer « rCSI phase 3 or above (19+) » par région entre les enquêtes 2022 PDM et 2023 PDM."
    assert got[1].startswith("Quelles régions ont la valeur la plus élevée") and got[1].endswith("2023 PDM ?")


def test_after_a_document_search_a_data_question_on_the_same_topic():
    got = after("What are the FCS thresholds?", ("search_documents", {"query": "food consumption score thresholds"}))
    assert got == [f"How has {followups._label('fcs_pb', 'en')} changed across the rounds?"]


def test_after_a_merge_trace_the_values_and_the_issues():
    got = after("How was rCSIBorrow merged?", ("trace_variable", {"variable": "rCSIBorrow"}))
    assert got == ["How is rCSIBorrow distributed in the merged file, round by round?", "Which data issues concern rCSIBorrow?"]


def test_at_most_three_without_repeats_and_none_from_a_failed_call():
    got = after("everything", ("get_indicator", {"indicator": "fcs_pb"}), ("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"}),
                ("profile_indicator", {"indicator": "lcs_em"}))
    assert len(got) == 3 and len(set(got)) == 3
    assert after("x", ("rank_regions", {"indicator": "nope", "round_id": "R10"})) == []
    assert after("x", ("list_rounds", {})) == [] and followups.build("x", []) == []


def test_a_hidden_region_is_never_the_top_region():
    tools.begin_question()
    TOOL["get_indicator"].call({"indicator": "fcs_pb", "breakdown": "region", "rounds": "R10"})
    hidden = set(tools.RESULTS["R1"]["rows"].query("suppressed")["group"])
    got = after("Which region ranks first?", ("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"}))
    assert hidden and not any(h in q for q in got for h in hidden)


def test_no_follow_up_asks_for_a_cause_a_forecast_or_advice():
    banned = re.compile(r"\b(why|cause|because|forecast|predict|will|should|recommend|pourquoi|cause|prévision|prévoir|"
                        r"devrait|recommand)", re.IGNORECASE)
    for en, fr in followups.TEMPLATES.values():
        assert not banned.search(en) and not banned.search(fr), (en, fr)
        assert "—" not in en + fr and "–" not in en + fr


# ---- In the web app ---------------------------------------------------------------------------------------------

def test_the_answer_carries_its_follow_ups_and_the_chat_keeps_them(tmp_path):
    c = signed_in(tmp_path, scripted([[("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"})]]))
    answer = sse(c.post("/api/chat/stream", json={"question": "Which regions are worst?"}))[-1]
    assert answer["type"] == "answer" and 2 <= len(answer["followups"]) <= 3
    turn = c.get(f"/api/chats/{answer['chat_id']}").json()["turns"][0]
    assert turn["followups"] == answer["followups"]


def test_no_follow_ups_after_an_error_a_refusal_or_for_the_example(tmp_path):
    def broken():
        raise RuntimeError("no")

    c = signed_in(tmp_path, broken)
    event = sse(c.post("/api/chat/stream", json={"question": "x"}))[-1]
    assert event["type"] == "error" and "followups" not in event

    def refusing():
        client = ScriptedClient([])
        client.beta.messages.create = lambda **kw: NS(content=[], stop_reason="refusal", usage=usage())
        return WfpAgent(client=client)

    c = signed_in(tmp_path, refusing, email="ben@example.org")
    assert sse(c.post("/api/chat/stream", json={"question": "x"}))[-1]["followups"] == []
    assert "followups" not in c.post("/api/example").json()["turn"]


def test_a_failure_of_the_builder_never_costs_the_answer(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(webapp.followups, "build", boom)
    c = signed_in(tmp_path, scripted([[("list_rounds", {})]]))
    answer = sse(c.post("/api/chat/stream", json={"question": "rounds?"}))[-1]
    assert answer["type"] == "answer" and answer["text"] == "Done." and answer["followups"] == []
