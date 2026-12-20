"""The model provider: one call that takes the instructions, the messages and the tool definitions, and returns a
normalized result (text, tool calls, stop reason, token usage), whatever serves the model.

Two providers:
  - anthropic (default): Claude through the Anthropic API, as before this layer existed.
  - openai_compatible: any server of the OpenAI Chat Completions API with tools, over HTTP: a local model behind
    Ollama, a llama.cpp server or vLLM, on this computer or on the partner's network.

Configured by environment variables (README, "Model provider"):
  WFP_AGENT_PROVIDER     anthropic (default) or openai_compatible
  WFP_AGENT_MODEL        the model id (default claude-opus-5-5 for anthropic; required for openai_compatible)
  WFP_AGENT_BASE_URL     the server's address (anthropic: the API's own by default; openai_compatible: required,
                         e.g. http://127.0.0.1:8080/v1)
  WFP_AGENT_API_KEY_ENV  the name of the variable that holds the key (anthropic: ANTHROPIC_API_KEY; openai_compatible:
                         none by default, as a local server usually needs no key)
  WFP_AGENT_TIMEOUT      seconds allowed for one model request (default: the time allowed for a question)

Messages are kept in a neutral form between the agent and the providers:
  {"role": "user" | "assistant", "content": str}                       a question or an earlier answer
  {"role": "assistant", "content": str, "tool_calls": [ToolCall], "raw": ...}   a turn that called tools
  {"role": "tool", "results": [ToolResult]}                            what the tools returned
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlparse

ANTHROPIC = "anthropic"
OPENAI_COMPATIBLE = "openai_compatible"
PROVIDERS = (ANTHROPIC, OPENAI_COMPATIBLE)
DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
ANTHROPIC_HOST = "api.anthropic.com"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ProviderError(RuntimeError):
    """The model server could not be used: misconfigured, unreachable, or an answer that cannot be read."""


class ProviderTimeout(ProviderError):
    """The model server did not answer in time."""


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict | None
    # Set when the model's call cannot be used as it is (arguments that are not a JSON object).
    error: str = ""


@dataclass
class ToolResult:
    id: str
    name: str
    content: str
    is_error: bool = False


@dataclass
class Result:
    """One model turn, normalized. stop_reason: end_turn, tool_use, max_tokens, refusal, pause_turn or other."""
    text: list[str] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0})
    # The provider's own form of the turn, sent back as it is (Claude's thinking blocks must be).
    raw: Any = None


class Provider(Protocol):
    name: str
    model: str

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int, timeout: float) -> Result: ...


# ---- Configuration ---------------------------------------------------------------------------------------------

@dataclass
class Config:
    provider: str
    model: str
    base_url: str
    api_key_env: str
    timeout: float | None

    @property
    def host(self) -> str:
        """The host the model requests go to."""
        if not self.base_url:
            return ANTHROPIC_HOST if self.provider == ANTHROPIC else ""
        return (urlparse(self.base_url).hostname or "").lower()


def config(env: dict | None = None) -> Config:
    env = os.environ if env is None else env
    provider = env.get("WFP_AGENT_PROVIDER", ANTHROPIC).strip().lower() or ANTHROPIC
    if provider not in PROVIDERS:
        raise ProviderError(f"WFP_AGENT_PROVIDER must be one of {', '.join(PROVIDERS)}, not '{provider}'.")
    model = env.get("WFP_AGENT_MODEL", "").strip() or (DEFAULT_ANTHROPIC_MODEL if provider == ANTHROPIC else "")
    timeout = env.get("WFP_AGENT_TIMEOUT", "").strip()
    return Config(provider, model, env.get("WFP_AGENT_BASE_URL", "").strip(),
                  env.get("WFP_AGENT_API_KEY_ENV", "").strip() or ("ANTHROPIC_API_KEY" if provider == ANTHROPIC else ""),
                  float(timeout) if timeout else None)


def make_provider(cfg: Config | None = None, client: Any = None, timeout: float = 180, effort: str = "high") -> Provider:
    """The configured provider. client: an Anthropic client to use (tests pass a scripted one)."""
    cfg = cfg or config()
    if cfg.provider == ANTHROPIC:
        return AnthropicProvider(cfg, client=client, timeout=cfg.timeout or timeout, effort=effort)
    return OpenAICompatibleProvider(cfg, timeout=cfg.timeout or timeout)


def tool_definitions(tools: list) -> list[dict]:
    """Neutral tool definitions (name, description, JSON schema of the arguments) from the agent's tools."""
    return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in tools]


# ---- Anthropic -----------------------------------------------------------------------------------------------------

class AnthropicProvider:
    """Claude through the Anthropic API, with the request the agent always sent: the instructions cached, the effort,
    and the server-side fallback when the model declines."""

    name = ANTHROPIC

    def __init__(self, cfg: Config, client: Any = None, timeout: float = 180, effort: str = "high"):
        self.model, self.effort, self.cfg, self.timeout = cfg.model, effort, cfg, timeout
        if client is None:
            import anthropic

            kw: dict[str, Any] = {"timeout": timeout}
            if cfg.base_url:
                kw["base_url"] = cfg.base_url
            if cfg.api_key_env and os.environ.get(cfg.api_key_env):
                kw["api_key"] = os.environ[cfg.api_key_env]
            client = anthropic.Anthropic(**kw)
        self.client = client

    @staticmethod
    def wire(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m["role"] == "tool":
                out.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r.id, "content": r.content, **({"is_error": True} if r.is_error else {})}
                    for r in m["results"]]})
            elif m.get("tool_calls") is not None:
                out.append({"role": "assistant", "content": m["raw"]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int, timeout: float) -> Result:
        msg = self.client.beta.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            # The fixed system prompt (and the tool definitions before it) is cached across questions.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=tools,
            messages=self.wire(messages),
            output_config={"effort": self.effort},
            # The whole request is cached too, not only the instructions: each round of the tool loop sends the
            # earlier rounds again, and they are then read from the cache (0.05 times the input price on Opus 5.5).
            cache_control={"type": "ephemeral"},
            # Thinking is always on for Claude Opus 5.5. A thinking block the API cannot match to this conversation,
            # such as one the fallback model wrote after a refusal, is dropped instead of failing the request.
            thinking={"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
            # If the model declines a request, the API retries it on a fallback model automatically.
            betas=["server-side-fallback-2026-07-01", "thinking-binding-controls-2026-08-01"],
            fallbacks="default",
            timeout=min(timeout, self.timeout),
        )
        u = msg.usage
        usage = {"input": u.input_tokens or 0, "output": u.output_tokens or 0,
                 "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                 "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}
        text = [b.text for b in msg.content if b.type == "text"]
        calls = [ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else None,
                          "" if isinstance(b.input, dict) else "the arguments are not a JSON object")
                 for b in msg.content if b.type == "tool_use"]
        if hasattr(msg, "to_param"):
            raw = msg.to_param()["content"]
        else:  # a scripted stand-in
            raw = [{"type": "text", "text": b.text} if b.type == "text" else
                   {"type": "tool_use", "id": b.id, "name": b.name, "input": b.input} for b in msg.content]
        return Result(text, calls, msg.stop_reason or "end_turn", usage, raw)


# ---- OpenAI-compatible (local models) --------------------------------------------------------------------------------

FINISH = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens",
          "content_filter": "refusal"}


class OpenAICompatibleProvider:
    """A server of the OpenAI Chat Completions API with tools (Ollama, llama.cpp server, vLLM...), over HTTP with
    httpx. transport: an httpx transport to use instead of the network (tests)."""

    name = OPENAI_COMPATIBLE

    def __init__(self, cfg: Config, timeout: float = 180, transport: Any = None):
        if not cfg.model:
            raise ProviderError("Set WFP_AGENT_MODEL to the model id the server knows (openai_compatible has no default).")
        if not cfg.base_url.startswith(("http://", "https://")):
            raise ProviderError("Set WFP_AGENT_BASE_URL to the server's address, e.g. http://127.0.0.1:8080/v1.")
        import httpx

        self.model, self.cfg, self.timeout = cfg.model, cfg, timeout
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(cfg.api_key_env, "") if cfg.api_key_env else ""
        if cfg.api_key_env and not key:
            raise ProviderError(f"WFP_AGENT_API_KEY_ENV names {cfg.api_key_env}, which is not set.")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self.http = httpx.Client(base_url=cfg.base_url.rstrip("/") + "/", headers=headers, timeout=timeout, transport=transport)

    @staticmethod
    def wire(system: str, messages: list[dict]) -> list[dict]:
        out: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "tool":
                out += [{"role": "tool", "tool_call_id": r.id, "content": r.content} for r in m["results"]]
            elif m.get("tool_calls") is not None:
                out.append({"role": "assistant", "content": m["content"] or None, "tool_calls": [
                    {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.input or {})}}
                    for c in m["tool_calls"]]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int, timeout: float) -> Result:
        import httpx

        body = {"model": self.model, "max_tokens": max_tokens, "messages": self.wire(system, messages),
                "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                            "parameters": t["input_schema"]}} for t in tools]}
        try:
            timeout = min(timeout, self.timeout)
            r = self.http.post("chat/completions", json=body, timeout=timeout)
        except httpx.TimeoutException as e:
            raise ProviderTimeout(f"The model server at {self.cfg.host} did not answer within {timeout:.0f} s.") from e
        except httpx.HTTPError as e:
            raise ProviderError(f"Could not reach the model server at {self.cfg.host} ({type(e).__name__}).") from e
        if r.status_code >= 400:
            raise ProviderError(f"The model server at {self.cfg.host} answered HTTP {r.status_code}.")
        try:
            data = r.json()
            choice = data["choices"][0]
            msg = choice.get("message") or {}
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"The model server at {self.cfg.host} sent an answer that is not a chat completion.") from e
        calls = []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function") or {}
            args, error = fn.get("arguments"), ""
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    args, error = None, "the arguments are not valid JSON"
            if not isinstance(args, dict) and not error:
                args, error = None, "the arguments are not a JSON object"
            calls.append(ToolCall(c.get("id") or f"call_{uuid.uuid4().hex[:12]}", str(fn.get("name") or ""), args, error))
        u = data.get("usage") or {}
        cached = ((u.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0
        usage = {"input": max(0, (u.get("prompt_tokens") or 0) - cached), "output": u.get("completion_tokens") or 0,
                 "cache_read": cached, "cache_write": 0}
        stop = FINISH.get(choice.get("finish_reason") or "", "end_turn")
        if calls and stop == "end_turn":  # some servers say "stop" even when they call tools
            stop = "tool_use"
        text = [msg["content"]] if isinstance(msg.get("content"), str) and msg["content"].strip() else []
        return Result(text, calls, stop, usage, None)
