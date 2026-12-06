"""A stand-in for the Anthropic client: it replays scripted tool calls, which the agent's own loop runs through the
real tools, so the tests exercise the whole loop (tools, results, publishing, streaming) with no API key. It says
nothing about how the real model would choose; the live evals (evals/run_evals.py) do that."""
from types import SimpleNamespace as NS


def text(s):
    return NS(type="text", text=s)


def usage():
    return NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0)


def tool_use(i, name, args):
    return NS(type="tool_use", id=f"toolu_{i:03d}", name=name, input=args)


def rounds_done(messages):
    """How many tool rounds of the current question are already in the messages: the tool results since the
    question (the last message whose content is plain text)."""
    last_question = max(i for i, m in enumerate(messages) if isinstance(m["content"], str))
    return sum(1 for m in messages[last_question + 1:] if m["role"] == "user")


class ScriptedClient:
    """script = a list of steps; a step is [(tool name, arguments), ...]; `answer` is the final text. Each call to
    messages.create returns the next step as tool calls, then the answer."""

    def __init__(self, script, answer="Done."):
        self.script, self.answer = script, answer
        self.calls = []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        n = rounds_done(kw["messages"])
        if n < len(self.script):
            blocks = [tool_use(100 * n + j, name, args) for j, (name, args) in enumerate(self.script[n])]
            return NS(content=blocks, stop_reason="tool_use", usage=usage())
        return NS(content=[text(self.answer)], stop_reason="end_turn", usage=usage())
