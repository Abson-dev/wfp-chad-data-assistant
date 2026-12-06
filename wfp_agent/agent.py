"""The WFP Chad data assistant: Claude with read-only tools over the aggregate and metadata tables."""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

from . import __version__, grounding, results, tools

# Trust the certificates of the operating system, not only Python's own list: on networks that inspect HTTPS
# (CGIAR's Cato Networks, Zscaler...) the API's certificate is signed by the network's root, which Windows trusts.
# Certificates are still verified. WFP_AGENT_SYSTEM_CERTS=false turns it off.
if os.environ.get("WFP_AGENT_SYSTEM_CERTS", "true").lower() != "false":
    try:
        import truststore

        truststore.inject_into_ssl()
    except ImportError:
        pass

MODEL = os.environ.get("WFP_AGENT_MODEL", "claude-opus-5-5")
# Claude Opus 5.5 defaults to medium effort; set it explicitly. Thinking is adaptive (always on for this model).
EFFORT = os.environ.get("WFP_AGENT_EFFORT", "high")
SYSTEM = (Path(__file__).with_name("system_prompt.md")).read_text(encoding="utf-8")


@dataclass
class Answer:
    text: str
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    refused: bool = False
    published: dict | None = None
    # Which figures of the answer were found in the tool results (grounding.check).
    grounding: dict = field(default_factory=lambda: {"checked": 0, "skipped": 0, "unverified": [], "from_question": [], "ok": True})
    # What produced the answer: model, effort and the version of the data, for the downloadable trace.
    provenance: dict = field(default_factory=dict)
    tool_outputs: list[str] = field(default_factory=list)
    # The cautions of all of this question's tool results (tools.question_cautions), shown under the answer by the
    # server whatever the model wrote and whether or not it published a table. A question answered without any tool
    # call carries over the cautions of the earlier answer, labelled as such (carried_cautions).
    cautions: list[str] = field(default_factory=list)
    # Tokens by kind, for the cost of a question: input not read from the cache, output, cache reads and cache writes.
    # input_tokens above is the sum of the three kinds of input.
    usage: dict = field(default_factory=dict)


# The label of a caution carried over from the earlier answer to a follow-up that called no tool.
EARLIER = "From the earlier answer: "


def carried_cautions(own: list[str], used_tools: bool, earlier: list[str]) -> list[str]:
    """The cautions to show under an answer. A question that called tools shows only its own. One answered from the
    conversation alone (no tool call) still rests on the earlier answer's tables: it shows that answer's cautions,
    each labelled as coming from the earlier answer."""
    if used_tools or not earlier:
        return own
    carried = [EARLIER + c.removeprefix(EARLIER) for c in earlier]
    return list(dict.fromkeys(own + carried))


class WfpAgent:
    """Multi-turn assistant. Each question runs a tool loop; earlier questions and answers are kept
    as conversation history so follow-ups ("and in Lac?") work."""

    def __init__(self, client: anthropic.Anthropic | None = None, max_iterations: int | None = None):
        # A stalled request must not outlive the time allowed for a question.
        self.client = client or anthropic.Anthropic(timeout=tools.LIMITS["seconds_per_question"])
        self.max_iterations = max_iterations or tools.LIMITS["max_tool_rounds"]
        self.history: list[dict] = []
        # The cautions of the last answer, carried over to a follow-up answered without any tool call.
        self.earlier_cautions: list[str] = []

    def ask(self, question: str, on_event: Callable[[dict], None] | None = None) -> Answer:
        tools.begin_question(on_event)
        deadline = time.monotonic() + tools.LIMITS["seconds_per_question"]
        messages = self.history + [{"role": "user", "content": question}]
        runner = self.client.beta.messages.tool_runner(
            model=MODEL,
            max_tokens=16000,
            # The fixed system prompt (and the tool definitions before it) is cached across questions.
            system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            tools=tools.TOOLS,
            messages=messages,
            output_config={"effort": EFFORT},
            # If the model declines a request, the API retries it on a fallback model automatically.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            max_iterations=self.max_iterations,
        )
        last, timed_out = None, False
        usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        for message in runner:
            last = message
            usage["input"] += message.usage.input_tokens
            usage["cache_read"] += message.usage.cache_read_input_tokens or 0
            usage["cache_write"] += message.usage.cache_creation_input_tokens or 0
            usage["output"] += message.usage.output_tokens
            if time.monotonic() > deadline:
                timed_out = True
                break

        n_in, n_out = usage["input"] + usage["cache_read"] + usage["cache_write"], usage["output"]
        if last is None:
            return Answer("No response from the model.", cautions=self._cautions(), usage=usage)
        if last.stop_reason == "refusal":
            text, refused = "The model declined this request.", True
        else:
            text = "\n".join(b.text for b in last.content if b.type == "text").strip()
            refused = False
            if last.stop_reason == "max_tokens":
                text += "\n\n[Answer cut off at the token limit.]"
            elif timed_out or last.stop_reason == "tool_use":
                # A question that uses up its time or its tool rounds says so rather than end on nothing.
                text = (text + "\n\n[Stopped at the limit for one question: narrow it and ask again.]").strip()
        # Every figure of the answer must come from this question's tool results. The question, the earlier turns and
        # the instructions are not sources: a figure found only there is reported apart (grounding.check).
        earlier = [m["content"] for m in self.history if isinstance(m.get("content"), str)]
        checked = Answer("").grounding
        if text and not refused:
            checked = grounding.check(text, list(tools.OUTPUTS), unchecked=[question, *earlier, SYSTEM])
        # Keep only the question and the final answer in the history (append-only).
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": text or "(no text)"}]
        published = tools.PUBLISHED[0] if tools.PUBLISHED else results.default_publication(
            tools.RESULTS, tools._table("rounds.csv")["round"].tolist(), tools.LIMITS)
        if published:
            published = {**published, "dashboard": tools.dashboard_link(published["source"]["tool"])}
        return Answer(text, list(tools.TRACE), n_in, n_out, refused, published, checked, provenance(),
                      list(tools.OUTPUTS), self._cautions(), usage)

    def _cautions(self) -> list[str]:
        """This question's cautions (or the earlier answer's, carried over), remembered for the next question."""
        out = carried_cautions(tools.question_cautions(), bool(tools.TRACE), self.earlier_cautions)
        self.earlier_cautions = out
        return out

    def reset(self) -> None:
        self.history.clear()
        self.earlier_cautions = []


def provenance() -> dict:
    """The model and the data behind an answer, so that a reader can see what produced it and rebuild it."""
    try:
        info = tools.build_info()
    except FileNotFoundError:
        info = {}
    keep = ("merged_file", "built_at", "dashboard_run", "synthetic", "households", "columns")
    return {"model": MODEL, "effort": EFFORT, "agent_version": __version__, "data": {k: info[k] for k in keep if k in info}}
