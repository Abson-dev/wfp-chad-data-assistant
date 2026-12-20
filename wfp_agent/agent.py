"""The WFP Chad data assistant: a model (Claude by default, see llm.py) with read-only tools over the aggregate and
metadata tables."""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import pandas as pd

from . import __version__, grounding, llm, results, tools
from . import documents as refdocs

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
    grounding: dict = field(default_factory=lambda: {"checked": 0, "skipped": 0, "verified": [], "unverified": [], "from_question": [],
                                                     "unit_mismatch": [], "unit_unchecked": 0, "direction_mismatch": [],
                                                     "from_documents": [], "documents_checked": 0, "ok": True})
    # What produced the answer (provenance()): model, assistant version and commit, data version and fingerprint, demo
    # or real data, rounds and periods covered. Shown under the answer and kept in the trace.
    provenance: dict = field(default_factory=dict)
    tool_outputs: list[str] = field(default_factory=list)
    # The cautions of all of this question's tool results (tools.question_cautions), shown under the answer by the
    # server whatever the model wrote and whether or not it published a table. A question answered without any tool
    # call carries over the cautions of the earlier answer, labelled as such (carried_cautions).
    cautions: list[str] = field(default_factory=list)
    # Tokens by kind, for the cost of a question: input not read from the cache, output, cache reads and cache writes.
    # input_tokens above is the sum of the three kinds of input.
    usage: dict = field(default_factory=dict)
    # The reference documents the answer cites (documents.cited): id, title, organisation, year, pages, url, licence.
    documents_cited: list[dict] = field(default_factory=list)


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
            checked = grounding.check(text, list(tools.OUTPUTS), unchecked=unchecked, documents=list(tools.DOC_OUTPUTS))
            # A stated change or a unit that contradicts the tool results: the model corrects its answer, once, if the
            # question has a model call and time left. The check shown is that of the answer kept.
            fix = grounding.problems(checked)
            left = deadline - time.monotonic()
            if fix and last.stop_reason == "end_turn" and not timed_out and calls < self.max_iterations and left > 0:
                calls += 1
                corrected = self._correct(messages, text, fix, definitions, left, usage)
                if corrected:
                    text = corrected
                    checked = {**grounding.check(text, list(tools.OUTPUTS), unchecked=unchecked,
                                                 documents=list(tools.DOC_OUTPUTS)), "corrected": True}
                n_in, n_out = usage["input"] + usage["cache_read"] + usage["cache_write"], usage["output"]
        # Keep only the question and the final answer in the history (append-only).
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": text or "(no text)"}]
        published = tools.PUBLISHED[0] if tools.PUBLISHED else results.default_publication(
            tools.RESULTS, tools._table("rounds.csv")["round"].tolist(), tools.LIMITS)
        prov = provenance(tools.RESULTS)
        cited = refdocs.cited(text, tools.DOC_HITS) if text and not refused else []
        return Answer(text, list(tools.TRACE), n_in, n_out, refused, with_provenance(published, prov), checked, prov,
                      tools.tool_outputs(), self._cautions(), usage, cited)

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


@cache
def agent_commit() -> str:
    """The git commit of the assistant's code: WFP_AGENT_COMMIT when set (an install without .git), else read from
    .git (no subprocess), else "unknown"."""
    if env := os.environ.get("WFP_AGENT_COMMIT", "").strip():
        return env[:40]
    git = tools.AGENT_DIR / ".git"
    try:
        if git.is_file():  # a worktree: "gitdir: <path>"
            git = Path(git.read_text(encoding="utf-8").split(":", 1)[1].strip())
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head[:40]
        ref = head[4:].strip()
        common = (git / (git / "commondir").read_text(encoding="utf-8").strip()).resolve() if (git / "commondir").exists() else git
        for folder in (git, common):
            if (folder / ref).is_file():
                return (folder / ref).read_text(encoding="utf-8").strip()[:40]
        packed = common / "packed-refs"
        for line in packed.read_text(encoding="utf-8").splitlines() if packed.is_file() else []:
            if line.endswith(" " + ref):
                return line.split()[0][:40]
    except (OSError, IndexError):
        pass
    return "unknown"


# The arguments of a tool call that name rounds.
ROUND_ARGS = ("round_id", "round_a", "round_b", "rounds")


def coverage(tables: list[tuple[pd.DataFrame, dict]]) -> dict:
    """The rounds (id and label, in survey order) and the years or periods that tables cover, from their round_id,
    year and period columns and the round arguments of their tool calls. Names and dates only, never a value."""
    ids, periods = set(), set()
    for df, args in tables:
        if "round_id" in df.columns:
            ids.update(df["round_id"].dropna().astype(str))
        for k in ROUND_ARGS:
            if args.get(k):
                ids.update(tools._round_ids(str(args[k])))
        for col in ("year", "period"):
            if col in df.columns:
                periods.update(df[col].dropna().astype(str))
    try:
        rounds = tools._table("rounds.csv")
    except FileNotFoundError:
        return {"rounds": sorted(ids), "periods": sorted(periods)[:12]}
    named = [f"{rid} ({label})" for rid, label in zip(rounds["round_id"], rounds["round"], strict=True) if rid in ids]
    return {"rounds": named, "periods": sorted(periods)[:12]}


def provenance(stored: dict | None = None) -> dict:
    """What produced an answer, so that a reader can see it and rebuild it: the model, the assistant's version and
    commit, the data (merged file, build date, fingerprint of the tables), demo or real data, the version of the
    reference document index (build date, manifest fingerprint, documents; None without an index), and the rounds and
    periods of the question's tables (stored: tools.RESULTS). Names, dates, hashes and versions only."""
    try:
        info = tools.build_info()
    except FileNotFoundError:
        info = {}
    keep = ("merged_file", "built_at", "dashboard_run", "synthetic", "tables_fingerprint")
    out = {"model": MODEL, "provider": PROVIDER.provider, "effort": EFFORT, "agent_version": __version__,
           "agent_commit": agent_commit(), "data_mode": "demo" if info.get("synthetic") else "real" if info else "none",
           "data": {k: info[k] for k in keep if k in info}, "documents": refdocs.index_info()}
    if stored is not None:
        out.update(coverage([(s["rows"], s.get("args") or {}) for s in stored.values()]))
    return out


def with_provenance(published: dict | None, answer_provenance: dict) -> dict | None:
    """A published table or chart with its dashboard link and its own provenance: the tool and its arguments, the
    rounds and periods of its rows, the cautions of its tool result (coverage notes), and the versions of the answer."""
    if not published:
        return published
    source = published["source"]
    stored = tools.RESULTS.get(published.get("result_id", ""), {})
    keep = ("model", "agent_version", "agent_commit", "data_mode", "data")
    return {**published, "dashboard": tools.dashboard_link(source["tool"]),
            "provenance": {"tool": source["tool"], "args": source.get("args") or {},
                           **coverage([(pd.DataFrame(published.get("rows") or []), source.get("args") or {})]),
                           "notes": list(stored.get("cautions") or []),
                           **{k: answer_provenance[k] for k in keep if k in answer_provenance}}}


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
