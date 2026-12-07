"""The cautions of the tool results reach the reader whatever the model writes: each tool stores its cautions with its
result, and the server shows the union of all of a question's cautions under the answer (web app and ask.py)."""
from types import SimpleNamespace as NS

from scripted_model import ScriptedClient
from webutil import scripted, signed_in, sse

import ask
from wfp_agent import tools
from wfp_agent.agent import EARLIER, Answer, WfpAgent


def has(cautions, *words):
    return any(all(w in c for w in words) for c in cautions)


# ---- Each tool stores its cautions with its result ---------------------------------------------------------

def test_comparing_rounds_of_two_series_stores_the_caution_with_the_result():
    rid = tools.compare_rounds.call({"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"}).split()[1]
    stored = tools.RESULTS[rid]["cautions"]
    assert has(stored, "Different series", "not comparable")
    assert has(stored, "no significance test")


def test_comparing_rounds_of_one_series_has_no_series_caution():
    rid = tools.compare_rounds.call({"indicator": "fcs_pb", "round_a": "R08", "round_b": "R10"}).split()[1]
    stored = tools.RESULTS[rid]["cautions"]
    assert not has(stored, "Different series") and has(stored, "no significance test")


def test_suppressed_regions_and_flags_are_cautions():
    rid = tools.rank_regions.call({"indicator": "fcs_pb", "round_id": "R10"}).split()[1]
    # The small region, and the next smallest hidden with it.
    assert has(tools.RESULTS[rid]["cautions"], "2 regional cell", "fewer than 30 households", "hidden with such a cell")
    assert has(tools.RESULTS[rid]["cautions"], "next smallest", "provisional rule")
    tools.begin_question()
    rid = tools.get_indicator.call({"indicator": "lcs_em"}).split()[1]
    flagged = tools.RESULTS[rid]["rows"].query("flagged")
    assert len(flagged)
    reason = flagged["flag_reason"].iloc[0]
    assert has(tools.RESULTS[rid]["cautions"], flagged["round_id"].iloc[0], "known defect", reason)


def test_a_correlation_is_not_causation():
    rid = tools.relate_indicators.call({"indicator_x": "fcs_pb", "indicator_y": "rcsi_mean", "round_id": "R10"}).split()[1]
    assert has(tools.RESULTS[rid]["cautions"], "not causation")


def test_quoted_document_text_is_a_caution_even_without_a_stored_table():
    doc = tools._table("documents.csv")["doc_id"].iloc[0]
    tools.read_wfp_document.call({"document": doc, "pages": "1"})
    assert has(tools.question_cautions(), "quoted from WFP's published documents")
    tools.begin_question()
    rid = tools.search_wfp_documents.call({"query": "cost"}).split()[1]
    assert has(tools.RESULTS[rid]["cautions"], "quoted from WFP's published documents")


def test_a_refused_call_adds_no_caution():
    tools.compare_rounds.call({"indicator": "nope", "round_a": "R09", "round_b": "R10"})
    tools.rank_regions.call({"indicator": "fcs_pb", "round_id": "R10, R09"})
    assert tools.question_cautions() == []


# ---- The agent returns the union, whatever the model writes ------------------------------------------------

def test_the_caution_reaches_the_reader_when_the_model_publishes_nothing():
    """The model calls a tool with a caution, then answers without publishing and without the caution."""
    a = WfpAgent(client=ScriptedClient([[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})]],
                                       "It rose.")).ask("Did it rise?")
    assert a.text == "It rose." and not tools.PUBLISHED
    assert has(a.cautions, "Different series", "not comparable") and has(a.cautions, "no significance test")


def test_the_union_of_all_tool_results_without_duplicates():
    script = [[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"}),
               ("compare_rounds", {"indicator": "fcs_poor", "round_a": "R09", "round_b": "R10"})],
              [("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"})],
              [("publish_result", {"result_id": "R3", "chart": "bar", "x": "region", "y": "value"})]]
    a = WfpAgent(client=ScriptedClient(script, "Bars.")).ask("?")
    assert a.published["result_id"] == "R3"
    # The published table is the ranking; the cautions of the unpublished comparisons still reach the reader.
    assert has(a.cautions, "Different series") and has(a.cautions, "fewer than 30 households")
    # The two comparisons add the same cautions twice to the raw collection; the reader sees each once.
    assert len(tools.CAUTIONS) > len(set(tools.CAUTIONS))
    assert sorted(a.cautions) == sorted(set(tools.CAUTIONS)) and len(a.cautions) == len(set(a.cautions))


def test_cautions_are_shown_even_when_the_model_declines():
    client = ScriptedClient([])

    def create(**kw):
        usage = NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        if len(kw["messages"]) == 1:  # first the tool call, then the refusal
            call = NS(type="tool_use", id="toolu_1", name="compare_rounds",
                      input={"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})
            return NS(content=[call], stop_reason="tool_use", usage=usage)
        return NS(content=[], stop_reason="refusal", usage=usage)

    client.beta.messages.create = create
    a = WfpAgent(client=client).ask("q")
    assert a.refused and has(a.cautions, "Different series")


def test_a_new_question_that_calls_tools_shows_only_its_own_cautions():
    agent = WfpAgent(client=ScriptedClient([[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})]]))
    assert has(agent.ask("one").cautions, "Different series")
    agent.client.script = [[("list_rounds", {})]]
    assert set(agent.ask("two").cautions) <= {tools.DEMO_CAUTION}


def test_a_follow_up_without_any_tool_call_carries_over_the_earlier_cautions():
    agent = WfpAgent(client=ScriptedClient([[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})]]))
    first = agent.ask("one").cautions
    agent.client.script = []
    carried = agent.ask("And what does that mean?").cautions
    assert carried == [EARLIER + c for c in first] and has(carried, "From the earlier answer", "Different series")
    # A second follow-up without tools keeps them, labelled once.
    assert agent.ask("Again?").cautions == carried
    # A question that calls tools again shows only its own.
    agent.client.script = [[("list_rounds", {})]]
    assert set(agent.ask("three").cautions) <= {tools.DEMO_CAUTION}


# ---- The web app and the command line show them ------------------------------------------------------------

def test_the_web_answer_carries_and_keeps_the_cautions(tmp_path):
    c = signed_in(tmp_path, scripted([[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})]],
                                     "It rose."))
    last = sse(c.post("/api/chat/stream", json={"question": "rise?"}))[-1]
    assert last["type"] == "answer" and has(last["cautions"], "Different series")
    turn = c.get(f"/api/chats/{last['chat_id']}").json()["turns"][0]
    assert turn["cautions"] == last["cautions"]


def test_a_web_follow_up_without_tools_carries_over_the_cautions(tmp_path):
    scripts = iter([[[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})]], []])
    c = signed_in(tmp_path, lambda: WfpAgent(client=ScriptedClient(next(scripts), "It rose.")))
    first = sse(c.post("/api/chat/stream", json={"question": "rise?"}))[-1]
    second = sse(c.post("/api/chat/stream", json={"question": "why?", "chat_id": first["chat_id"]}))[-1]
    assert second["tool_calls"] == [] and second["cautions"] == [EARLIER + k for k in first["cautions"]]


def test_the_fixed_example_shows_its_cautions(tmp_path):
    c = signed_in(tmp_path)
    turn = c.post("/api/example").json()["turn"]
    assert has(turn["cautions"], "no significance test")


def test_the_command_line_prints_the_cautions(capsys):
    a = Answer("It rose.", cautions=["Different series (lean season vs post-harvest): not comparable as a trend."])
    ask.show(a, sources=False)
    out = capsys.readouterr().out
    assert "Read with care" in out and "- Different series (lean season vs post-harvest)" in out
    ask.show(Answer("Nothing to say."), sources=False)
    assert "Read with care" not in capsys.readouterr().out
