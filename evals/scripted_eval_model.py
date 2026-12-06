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
    """Answers each question of one conversation in turn: `turns` is a list of (reference calls, answer text)."""

    def __init__(self, turns: list[tuple[str, str]]):
        self.turns = list(turns)
        self.beta = NS(messages=NS(tool_runner=self.tool_runner))

    def tool_runner(self, **kw):
        reference, answer = self.turns.pop(0) if self.turns else ("", "No scripted answer.")
        by_name = {t.name: t for t in kw["tools"]}
        last = ""
        for name, args in parse_calls(reference):
            args = {k: (last if v == "$LAST" else v) for k, v in args.items()}
            out = by_name[name].call(args)
            if out.startswith("result_id:"):
                last = out.split()[1]
            yield NS(content=[], stop_reason="tool_use", usage=NS(**USAGE))
        yield NS(content=[NS(type="text", text=answer)], stop_reason="end_turn", usage=NS(**USAGE))
