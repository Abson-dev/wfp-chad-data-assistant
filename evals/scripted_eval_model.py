"""A scripted stand-in for the model, for `run_evals.py --dry-run`: no API key, no cost, no network.

For each question it runs the question's reference tool calls (questions.csv, column reference_call) through the
agent's real tools, then answers with a fixed text written from the expected values. So a dry run exercises the whole
pipeline (tools, figure check, grading, cost table, report) on the demo tables, and it checks one thing for real: the
expected values, computed apart from the tools (evals/expected/), are found in what the tools return.

It says nothing about the real model: its answers are written to pass. The scores of a dry run are not results.
"""
from __future__ import annotations

import shlex
from types import SimpleNamespace as NS

# Fixed token counts per model call, so that the cost table has something to add up.
USAGE = {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 0}


def parse_calls(reference: str) -> list[tuple[str, dict]]:
    """'get_indicator indicator=fcs_pb rounds=R10 ; list_rounds' -> [(tool, args), ...] (the syntax of wfp_cli.py)."""
    calls = []
    for part in (reference or "").split(" ; "):
        words = shlex.split(part.strip(), posix=True)
        if words:
            calls.append((words[0], dict(w.split("=", 1) for w in words[1:])))
    return calls


class ScriptedEvalClient:
    """Answers each question of one conversation in turn: `turns` is a list of (reference calls, answer text).

    It stands in for the Anthropic client's `beta.messages.create`: each call returns the next reference call of the
    current question as a tool call, which the agent's own loop runs through the real tools, then the answer. "$LAST"
    in an argument is the result id of the last tool result that gave one. A reference call that the tools reject
    stops the dry run, so a recipe that cannot run is never graded as if it had."""

    def __init__(self, turns: list[tuple[str, str]]):
        self.turns = list(turns)
        self.current: tuple[str, str] = ("", "No scripted answer.")
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        messages = kw["messages"]
        question = max(i for i, m in enumerate(messages) if isinstance(m["content"], str))
        results = [b for m in messages[question + 1:] if m["role"] == "user" for b in m["content"]]
        if not results:  # a new question of the conversation
            self.current = self.turns.pop(0) if self.turns else ("", "No scripted answer.")
        for r in results:
            if r.get("is_error"):
                raise RuntimeError(f"a reference call failed: {r['content']}")
        reference, answer = self.current
        calls = parse_calls(reference)
        n = len(results)
        if n < len(calls):
            ids = [str(r["content"]).split()[1] for r in results if str(r["content"]).startswith("result_id:")]
            name, args = calls[n]
            args = {k: (ids[-1] if v == "$LAST" and ids else v) for k, v in args.items()}
            block = NS(type="tool_use", id=f"toolu_{n:03d}", name=name, input=args)
            return NS(content=[block], stop_reason="tool_use", usage=NS(**USAGE))
        return NS(content=[NS(type="text", text=answer)], stop_reason="end_turn", usage=NS(**USAGE))
