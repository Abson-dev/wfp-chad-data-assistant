"""The WFP Chad data assistant: a model (Claude by default, see llm.py) with read-only tools over the aggregate and
metadata tables."""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, grounding, llm, results, tools

# Trust the certificates of the operating system, not only Python's own list: on networks that inspect HTTPS
# (CGIAR's Cato Networks, Zscaler...) the API's certificate is signed by the network's root, which Windows trusts.
# Certificates are still verified. WFP_AGENT_SYSTEM_CERTS=false turns it off.
if os.environ.get("WFP_AGENT_SYSTEM_CERTS", "true").lower() != "false":
    try:
        import truststore

        truststore.inject_into_ssl()
    except ImportError:
        pass

PROVIDER = llm.config()
MODEL = PROVIDER.model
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
    # Which figures of the answer were found in the tool results, and whether a stated change or a unit contradicts
    # them (grounding.check). "corrected": the model rewrote its answer once after the check found a mismatch.
    grounding: dict = field(default_factory=lambda: {"checked": 0, "skipped": 0, "unverified": [], "from_question": [],
                                                     "unit_mismatch": [], "unit_unchecked": 0, "direction_mismatch": [],
                                                     "ok": True})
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
# Sent once to the model when the check of its answer finds a stated change or a unit that contradicts the tool results.
CORRECT = ("The automatic check of your answer found a contradiction with the tool results: {problems} Write your whole "
           "answer again, with each of these sentences corrected from the tool results above, or the claim removed. "
           "Call no tool.")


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
    as conversation history so follow-ups ("and in Lac?") work.

    The loop is explicit (no SDK tool runner), so that any provider of llm.py runs it with the same limits: at most
    max_iterations model calls and seconds_per_question for the question (limits.json), each request bounded by the
    time left."""

    def __init__(self, client=None, max_iterations: int | None = None, provider: llm.Provider | None = None):
        # A stalled request must not outlive the time allowed for a question.
        self.provider = provider or llm.make_provider(PROVIDER, client=client, timeout=tools.LIMITS["seconds_per_question"],
                                                      effort=EFFORT)
        self.client = getattr(self.provider, "client", None)
        self.max_iterations = max_iterations or tools.LIMITS["max_tool_rounds"]
        self.history: list[dict] = []
        # The cautions of the last answer, carried over to a follow-up answered without any tool call.
        self.earlier_cautions: list[str] = []

    def ask(self, question: str, on_event: Callable[[dict], None] | None = None) -> Answer:
        tools.begin_question(on_event)
        deadline = time.monotonic() + tools.LIMITS["seconds_per_question"]
        messages = self.history + [{"role": "user", "content": question}]
        definitions = llm.tool_definitions(tools.TOOLS)
        last, timed_out, calls = None, False, 0
        usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        while calls < self.max_iterations:
            left = deadline - time.monotonic()
            if left <= 0:
                timed_out = True
                break
            last = self.provider.complete(SYSTEM, messages, definitions, 16000, left)
            calls += 1
            for k in usage:
                usage[k] += last.usage.get(k, 0)
            if time.monotonic() > deadline:
                timed_out = True
                break
            if last.stop_reason == "pause_turn":  # the server has not finished the turn: send it back to continue
                messages = messages + [{"role": "assistant", "content": "", "tool_calls": [], "raw": last.raw}]
                continue
            if last.stop_reason != "tool_use" or not last.tool_calls or calls >= self.max_iterations:
                break  # an answer, or out of rounds: calls made in the last round would never be answered
            messages = messages + [{"role": "assistant", "content": "\n".join(last.text), "tool_calls": last.tool_calls,
                                    "raw": last.raw},
                                   {"role": "tool", "results": [run_tool(c) for c in last.tool_calls]}]

        n_in, n_out = usage["input"] + usage["cache_read"] + usage["cache_write"], usage["output"]
        if last is None:
            return Answer("No response from the model.", cautions=self._cautions(), usage=usage)
        if last.stop_reason == "refusal":
            text, refused = "The model declined this request.", True
        else:
            text = "\n".join(last.text).strip()
            refused = False
            if last.stop_reason == "max_tokens":
                text += "\n\n[Answer cut off at the token limit.]"
            elif timed_out or last.stop_reason in ("tool_use", "pause_turn"):
                # A question that uses up its time or its tool rounds says so rather than end on nothing.
                text = (text + "\n\n[Stopped at the limit for one question: narrow it and ask again.]").strip()
        # Every figure of the answer must come from this question's tool results. The question, the earlier turns and
        # the instructions are not sources: a figure found only there is reported apart (grounding.check).
        earlier = [m["content"] for m in self.history if isinstance(m.get("content"), str)]
        checked = Answer("").grounding
        if text and not refused:
            unchecked = [question, *earlier, SYSTEM]
            checked = grounding.check(text, list(tools.OUTPUTS), unchecked=unchecked)
            # A stated change or a unit that contradicts the tool results: the model corrects its answer, once, if the
            # question has a model call and time left. The check shown is that of the answer kept.
            fix = grounding.problems(checked)
            left = deadline - time.monotonic()
            if fix and last.stop_reason == "end_turn" and not timed_out and calls < self.max_iterations and left > 0:
                calls += 1
                corrected = self._correct(messages, text, fix, definitions, left, usage)
                if corrected:
                    text = corrected
                    checked = {**grounding.check(text, list(tools.OUTPUTS), unchecked=unchecked), "corrected": True}
                n_in, n_out = usage["input"] + usage["cache_read"] + usage["cache_write"], usage["output"]
        # Keep only the question and the final answer in the history (append-only).
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": text or "(no text)"}]
        published = tools.PUBLISHED[0] if tools.PUBLISHED else results.default_publication(
            tools.RESULTS, tools._table("rounds.csv")["round"].tolist(), tools.LIMITS)
        if published:
            published = {**published, "dashboard": tools.dashboard_link(published["source"]["tool"])}
        return Answer(text, list(tools.TRACE), n_in, n_out, refused, published, checked, provenance(),
                      list(tools.OUTPUTS), self._cautions(), usage)

    def _correct(self, messages: list[dict], text: str, fix: list[str], definitions: list[dict], left: float,
                 usage: dict) -> str | None:
        """Ask the model once to correct the sentences the check found wrong. Returns the new answer, or None when the
        model gives no plain answer (a tool call, an error), in which case the first answer is kept, with its check."""
        ask = messages + [{"role": "assistant", "content": text},
                          {"role": "user", "content": CORRECT.format(problems=" ".join(fix))}]
        try:
            r = self.provider.complete(SYSTEM, ask, definitions, 16000, left)
        except Exception:  # the first answer and its check still stand
            return None
        for k in usage:
            usage[k] += r.usage.get(k, 0)
        new = "\n".join(r.text).strip()
        return new if r.stop_reason == "end_turn" and new else None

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
    return {"model": MODEL, "provider": PROVIDER.provider, "effort": EFFORT, "agent_version": __version__,
            "data": {k: info[k] for k in keep if k in info}}


TOOLS_BY_NAME = {t.name: t for t in tools.TOOLS}


def run_tool(call: llm.ToolCall) -> llm.ToolResult:
    """Run one tool call of the model. A call that cannot run (unknown tool, unreadable arguments, an error of the tool)
    gives the model an error to read, as the SDK's tool runner did, and the loop goes on."""
    tool = TOOLS_BY_NAME.get(call.name)
    if tool is None:
        return llm.ToolResult(call.id, call.name, f"Error: unknown tool '{call.name}'.", True)
    if call.error or call.input is None:
        return llm.ToolResult(call.id, call.name, f"Error: {call.error or 'no arguments'}. Call {call.name} again with "
                              "its arguments as a JSON object.", True)
    try:
        out = tool.call(call.input)
    except Exception as e:  # the model reads the error and can correct its call
        return llm.ToolResult(call.id, call.name, f"Error: {e!r}", True)
    return llm.ToolResult(call.id, call.name, out if isinstance(out, str) else str(out))
