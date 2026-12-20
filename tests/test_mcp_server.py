"""The MCP server: the same tools as the shell, their cautions and provenance in each result, and real data refused
without the agreement and a declared client provider. In process, on the invented dashboard."""
import anyio
import pytest
from mcp import Client

import mcp_server
from wfp_agent import agreement, tools


@pytest.fixture(autouse=True)
def fresh_store():
    mcp_server.RECENT.clear()


def session(work):
    async def go():
        async with Client(mcp_server.build_server()) as client:
            return await work(client)

    return anyio.run(go)


def test_lists_the_shell_tools_read_only():
    listed = session(lambda c: c.list_tools()).tools
    names = {t.name for t in listed}
    assert names == {t.name for t in tools.TOOLS} - {"publish_result"} | {"check_answer"}
    for t in listed:
        assert t.input_schema["type"] == "object"
        assert t.annotations.read_only_hint and not t.annotations.destructive_hint


def test_result_carries_cautions_and_provenance():
    r = session(lambda c: c.call_tool("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"}))
    text = r.content[0].text
    assert not r.is_error
    assert text.startswith("result_id:")
    assert "Cautions for the reader" in text and "SYNTHETIC DEMO DATA" in text
    assert "Provenance: data: demo (invented)" in text


def test_bad_arguments_and_unknown_tool_are_errors_the_model_can_read():
    r = session(lambda c: c.call_tool("rank_regions", {"nope": "1"}))
    assert r.is_error and "indicator" in r.content[0].text
    r = session(lambda c: c.call_tool("publish_result", {}))
    assert r.is_error and "Unknown tool" in r.content[0].text


def test_rules_prompt():
    got = session(lambda c: c.get_prompt("wfp_rules"))
    assert "publish_result" in got.messages[0].content.text


def test_real_data_need_agreement_and_declared_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(agreement, "is_synthetic", lambda data: False)
    monkeypatch.setenv(agreement.ENV, str(tmp_path / "none.json"))
    r = session(lambda c: c.call_tool("list_rounds", {}))
    assert r.is_error and "no agreement file" in r.content[0].text

    monkeypatch.setattr(agreement, "check_agreement", lambda: {"allowed_model_providers": ["local"]})
    monkeypatch.delenv(mcp_server.CLIENT_ENV, raising=False)
    assert mcp_server.CLIENT_ENV in mcp_server.client_refusal()
    monkeypatch.setenv(mcp_server.CLIENT_ENV, "anthropic")
    assert "does not allow the provider anthropic" in mcp_server.client_refusal()
    monkeypatch.setenv(mcp_server.CLIENT_ENV, "local")
    assert mcp_server.client_refusal() == ""


def first_value(text):
    """The region and value of the first row of a rank_regions result."""
    lines = text.splitlines()
    head = next(i for i, line in enumerate(lines) if line.startswith("region,value"))
    region, value = lines[head + 1].split(",")[:2]
    return region, value


def test_check_answer_verifies_a_figure_from_a_tool_result_and_not_an_invented_one():
    async def work(c):
        ranked = await c.call_tool("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"})
        region, value = first_value(ranked.content[0].text)
        good = await c.call_tool("check_answer", {"text": f"In {region}, {value}% of surveyed households (demo data).",
                                                  "question": "Which region is worst?"})
        bad = await c.call_tool("check_answer", {"text": f"In {region}, {value}% and 987.6% elsewhere."})
        asked = await c.call_tool("check_answer", {"text": "It is 76.4%.", "question": "Is it 76.4%?"})
        return value, good, bad, asked

    value, good, bad, asked = session(work)
    text = good.content[0].text
    assert not good.is_error and f"Found in the tool results: {value}." in text
    assert "Result: every figure checked was found, with no mismatch." in text and "1 from the data" in text
    text = bad.content[0].text
    assert "Not found in the tool results (fix or remove): 987.6." in text and "Result: fix what is listed" in text
    assert "Found only in the question or the instructions, not in a tool result (fix or remove): 76.4." in asked.content[0].text


def test_check_answer_reports_a_direction_and_documents_apart():
    async def work(c):
        await c.call_tool("search_documents", {"query": "food consumption score thresholds"})
        await c.call_tool("list_rounds", {})
        return await c.call_tool("check_answer", {"text": "Poor is a score up to 21. It rose from 45.2% to 38.1%."})

    text = session(work).content[0].text
    assert "1 from the data, 1 from the documents" in text
    assert "From the documents, not checked against the data (cite the document): 21." in text
    assert 'Direction contradicts the figures (fix): "It rose from 45.2% to 38.1%." says it rose' in text


def test_check_answer_without_tool_results_and_its_bounded_store():
    text = session(lambda c: c.call_tool("check_answer", {"text": "It is 45.2%."})).content[0].text
    assert "No tool result yet in this session" in text and "Not found in the tool results (fix or remove): 45.2." in text
    for _ in range(mcp_server.RECENT_OUTPUTS + 5):
        mcp_server.run_tool("list_rounds", {})
    assert len(mcp_server.RECENT) == mcp_server.RECENT_OUTPUTS == 40


def test_the_instructions_ask_for_the_check():
    assert "pass the draft to check_answer" in mcp_server.INSTRUCTIONS
    listed = {t.name: t for t in session(lambda c: c.list_tools()).tools}
    assert listed["check_answer"].annotations.read_only_hint and listed["check_answer"].input_schema["required"] == ["text"]
