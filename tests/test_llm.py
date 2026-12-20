"""The model provider layer (wfp_agent/llm.py): configuration, the Anthropic request, the OpenAI-compatible path over a
mocked transport and a real local HTTP server, and the agreement's check of the provider. No model is called."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace as NS

import httpx
import pytest
from test_agreement import TODAY, valid

from wfp_agent import agreement, llm, tools
from wfp_agent.agent import WfpAgent


def cfg(**kw):
    env = {"WFP_AGENT_PROVIDER": "openai_compatible", "WFP_AGENT_MODEL": "local-model", "WFP_AGENT_BASE_URL": "http://127.0.0.1:9/v1"}
    env.update(kw)
    return llm.config({k: v for k, v in env.items() if v is not None})


# ---- Configuration ----------------------------------------------------------------------------------------------

def test_the_default_is_anthropic_as_before():
    c = llm.config({})
    assert (c.provider, c.model, c.api_key_env, c.base_url, c.host) == ("anthropic", "claude-opus-5-5", "ANTHROPIC_API_KEY", "",
                                                                        "api.anthropic.com")
    assert llm.config({"WFP_AGENT_MODEL": "another-model"}).model == "another-model"
    assert llm.config({"WFP_AGENT_TIMEOUT": "30"}).timeout == 30.0


def test_a_bad_configuration_is_refused():
    with pytest.raises(llm.ProviderError, match="WFP_AGENT_PROVIDER"):
        llm.config({"WFP_AGENT_PROVIDER": "other"})
    with pytest.raises(llm.ProviderError, match="WFP_AGENT_MODEL"):
        llm.OpenAICompatibleProvider(cfg(WFP_AGENT_MODEL=None))
    with pytest.raises(llm.ProviderError, match="WFP_AGENT_BASE_URL"):
        llm.OpenAICompatibleProvider(cfg(WFP_AGENT_BASE_URL=None))
    with pytest.raises(llm.ProviderError, match="not set"):
        llm.OpenAICompatibleProvider(cfg(WFP_AGENT_API_KEY_ENV="WFP_TEST_NO_SUCH_KEY"))
    assert cfg().host == "127.0.0.1" and cfg().api_key_env == ""


# ---- Anthropic: the request the agent always sent ------------------------------------------------------------------

def test_the_anthropic_request_keeps_its_settings_and_sends_back_the_whole_turn():
    sent = []
    thinking = {"type": "thinking", "thinking": "...", "signature": "sig"}

    def create(**kw):
        sent.append(kw)
        if len(sent) == 1:
            blocks = [NS(type="thinking"), NS(type="tool_use", id="toolu_1", name="list_rounds", input={})]
            content = [thinking, {"type": "tool_use", "id": "toolu_1", "name": "list_rounds", "input": {}}]
            return NS(content=blocks, stop_reason="tool_use", to_param=lambda: {"role": "assistant", "content": content},
                      usage=NS(input_tokens=5, output_tokens=2, cache_read_input_tokens=100, cache_creation_input_tokens=7))
        return NS(content=[NS(type="text", text="Ten rounds.")], stop_reason="end_turn",
                  usage=NS(input_tokens=6, output_tokens=3, cache_read_input_tokens=100, cache_creation_input_tokens=0))

    agent = WfpAgent(client=NS(beta=NS(messages=NS(create=create))))
    a = agent.ask("How many rounds?")
    assert a.text == "Ten rounds." and [c["tool"] for c in a.tool_calls] == ["list_rounds"]
    first, second = sent
    assert first["betas"][0] == "server-side-fallback-2026-07-01" and first["fallbacks"] == "default"
    assert first["output_config"]["effort"] and first["model"] == llm.config().model
    # The thinking block goes back with the tool call, and the result comes as a tool_result of the same id.
    assert second["messages"][1] == {"role": "assistant", "content": [thinking, {"type": "tool_use", "id": "toolu_1",
                                                                                    "name": "list_rounds", "input": {}}]}
    result = second["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1" and result["content"].startswith("result_id:")
    assert a.usage == {"input": 11, "output": 5, "cache_read": 200, "cache_write": 7}
    assert a.input_tokens == 218 and a.provenance["provider"] == "anthropic"


def test_a_tool_error_goes_back_to_the_model():
    from wfp_agent.agent import run_tool

    assert run_tool(llm.ToolCall("1", "nope", {})).is_error
    bad = run_tool(llm.ToolCall("2", "get_indicator", None, "the arguments are not valid JSON"))
    assert bad.is_error and "not valid JSON" in bad.content
    assert run_tool(llm.ToolCall("3", "get_indicator", {"wrong": 1})).is_error  # a missing argument
    assert run_tool(llm.ToolCall("4", "list_rounds", {})).content.startswith("result_id:")


# ---- OpenAI-compatible, over a mocked transport ----------------------------------------------------------------------

def completion(content=None, calls=None, finish="stop", prompt=100, cached=0, out=20):
    msg = {"role": "assistant", "content": content}
    if calls is not None:
        msg["tool_calls"] = calls
    return {"choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": out, "prompt_tokens_details": {"cached_tokens": cached}}}


def call(i, name, arguments):
    return {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": arguments}}


def local_agent(handler, **env):
    provider = llm.OpenAICompatibleProvider(cfg(**env), transport=httpx.MockTransport(handler))
    return WfpAgent(provider=provider)


def test_a_tool_call_round_trip():
    bodies = []
    value = tools._table("indicators.csv").query("indicator == 'fcs_pb' and breakdown == 'national' and round_id == 'R10'")["as_merged"].iloc[0]

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if len(bodies) == 1:
            return httpx.Response(200, json=completion(None, [call(1, "get_indicator", json.dumps({"indicator": "fcs_pb", "rounds": "R10"}))],
                                                       "tool_calls", prompt=1000, cached=600))
        return httpx.Response(200, json=completion(f"It was {value:.1f}% in the 2023 Annual (unweighted).", prompt=1200, cached=900))

    a = local_agent(handler).ask("Poor or borderline FCS in the 2023 Annual?")
    assert f"{value:.1f}%" in a.text and a.grounding["ok"] and a.grounding["checked"] >= 1
    assert [c["tool"] for c in a.tool_calls] == ["get_indicator"]
    first, second = bodies
    assert first["model"] == "local-model" and first["max_tokens"] == 16000
    assert first["messages"][0]["role"] == "system" and first["messages"][-1] == {"role": "user", "content": "Poor or borderline FCS in the 2023 Annual?"}
    assert {t["function"]["name"] for t in first["tools"]} == {t.name for t in tools.TOOLS}
    assert all(t["type"] == "function" and "parameters" in t["function"] for t in first["tools"])
    assistant, result = second["messages"][-2:]
    assert assistant["tool_calls"][0]["id"] == "call_1" and json.loads(assistant["tool_calls"][0]["function"]["arguments"])["indicator"] == "fcs_pb"
    assert result["role"] == "tool" and result["tool_call_id"] == "call_1" and result["content"].startswith("result_id:")
    assert a.usage == {"input": 700, "output": 40, "cache_read": 1500, "cache_write": 0}


def test_a_malformed_or_unknown_tool_call_is_answered_with_an_error_and_the_loop_goes_on():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(200, json=completion(None, [call(1, "get_indicator", "{not json"), call(2, "drop_tables", "{}")],
                                                       "stop"))  # some servers say "stop" with tool calls
        return httpx.Response(200, json=completion("I could not read the tables."))

    a = local_agent(handler).ask("?")
    assert a.text == "I could not read the tables." and len(bodies) == 2
    errors = [m for m in bodies[1]["messages"] if m["role"] == "tool"]
    assert "not valid JSON" in errors[0]["content"] and "unknown tool" in errors[1]["content"]
    assert not a.tool_calls  # no tool ran


def test_a_timeout_and_a_server_error_are_reported():
    def slow(request):
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(llm.ProviderTimeout, match="did not answer"):
        local_agent(slow).ask("?")
    with pytest.raises(llm.ProviderError, match="HTTP 500"):
        local_agent(lambda r: httpx.Response(500, text="boom")).ask("?")
    with pytest.raises(llm.ProviderError, match="not a chat completion"):
        local_agent(lambda r: httpx.Response(200, json={"nothing": 1})).ask("?")
    import app as web

    assert "did not answer" in web.friendly_error(llm.ProviderTimeout("The model server at x did not answer within 3 s."))


def test_the_key_goes_in_a_bearer_header_when_one_is_named(monkeypatch):
    seen = []
    monkeypatch.setenv("WFP_TEST_LOCAL_KEY", "test-key-123")

    def handler(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json=completion("Done."))

    local_agent(handler, WFP_AGENT_API_KEY_ENV="WFP_TEST_LOCAL_KEY").ask("?")
    local_agent(handler).ask("?")
    assert seen == ["Bearer test-key-123", None]


def test_the_limits_hold_with_a_local_model():
    n = []

    def handler(request):
        n.append(1)
        return httpx.Response(200, json=completion(None, [call(len(n), "list_rounds", "{}")], "tool_calls"))

    agent = local_agent(handler)
    agent.max_iterations = 4
    a = agent.ask("?")
    assert len(n) == 4 and "limit for one question" in a.text


# ---- OpenAI-compatible, over a real local HTTP server -------------------------------------------------------------

class FakeServer(BaseHTTPRequestHandler):
    replies: list = []
    delay = 0.0

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(self.delay)
        body = json.dumps(self.replies.pop(0)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), FakeServer)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_a_round_trip_over_http(server):
    FakeServer.delay, FakeServer.replies = 0.0, [completion(None, [call(1, "list_rounds", "{}")], "tool_calls"),
                                                 completion("There are ten rounds.")]
    provider = llm.make_provider(cfg(WFP_AGENT_BASE_URL=server))
    a = WfpAgent(provider=provider).ask("How many rounds?")
    assert a.text == "There are ten rounds." and [c["tool"] for c in a.tool_calls] == ["list_rounds"]


def test_a_slow_server_times_out(server):
    FakeServer.delay, FakeServer.replies = 1.0, [completion("late")]
    provider = llm.make_provider(cfg(WFP_AGENT_BASE_URL=server, WFP_AGENT_TIMEOUT="0.2"))
    with pytest.raises(llm.ProviderTimeout):
        WfpAgent(provider=provider).ask("?")


# ---- The agreement covers the provider -------------------------------------------------------------------------------

def test_an_agreement_recorded_before_the_field_allows_anthropic_only(tmp_path):
    path = valid(tmp_path)
    assert agreement.check_agreement(path, TODAY, provider=llm.config({}))
    with pytest.raises(agreement.AgreementError, match="local"):
        agreement.check_agreement(path, TODAY, provider=cfg())


@pytest.mark.parametrize("allowed, hosts, env, ok", [
    (["local"], [], {}, True),                                                     # a server on this computer
    (["local"], [], {"WFP_AGENT_BASE_URL": "http://localhost:8080/v1"}, True),
    (["local"], [], {"WFP_AGENT_BASE_URL": "http://gpu.partner.example:8000/v1"}, False),
    (["local"], ["gpu.partner.example"], {"WFP_AGENT_BASE_URL": "http://gpu.partner.example:8000/v1"}, True),
    (["anthropic"], [], {}, False),
    (["local"], [], {"WFP_AGENT_PROVIDER": "anthropic", "WFP_AGENT_BASE_URL": None}, False),
    (["anthropic"], [], {"WFP_AGENT_PROVIDER": "anthropic", "WFP_AGENT_BASE_URL": "https://gateway.example/v1"}, False),
    (["anthropic"], ["gateway.example"], {"WFP_AGENT_PROVIDER": "anthropic", "WFP_AGENT_BASE_URL": "https://gateway.example/v1"}, True),
    (["anthropic", "local"], [], {}, True),
])
def test_real_data_need_an_allowed_provider(tmp_path, allowed, hosts, env, ok):
    path = valid(tmp_path, allowed_model_providers=allowed, model_hosts=hosts)
    provider = cfg(**env)
    if ok:
        assert agreement.check_agreement(path, TODAY, provider=provider)
    else:
        with pytest.raises(agreement.AgreementError, match="model"):
            agreement.check_agreement(path, TODAY, provider=provider)


def test_the_tools_refuse_real_tables_when_the_provider_is_not_allowed(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "build_info.json").write_text(json.dumps({"synthetic": False}), encoding="utf-8")
    in_force = {"signed_on": "2026-01-01", "expires_on": "2099-12-31"}
    monkeypatch.setenv(agreement.ENV, str(valid(tmp_path, allowed_model_providers=["anthropic"], **in_force)))
    monkeypatch.setenv("WFP_AGENT_PROVIDER", "openai_compatible")
    monkeypatch.setenv("WFP_AGENT_BASE_URL", "http://127.0.0.1:8080/v1")
    with pytest.raises(agreement.AgreementError, match="not in allowed_model_providers"):
        agreement.require(data)
    monkeypatch.setenv("WFP_AGENT_PROVIDER", "anthropic")
    monkeypatch.delenv("WFP_AGENT_BASE_URL")
    agreement.require(data)  # the same agreement, with the provider it allows


def test_the_example_lists_the_providers():
    example = json.loads((agreement.REPO / agreement.EXAMPLE).read_text(encoding="utf-8"))
    assert example["allowed_model_providers"] == ["anthropic"] and example["model_hosts"] == []
