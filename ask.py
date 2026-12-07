"""Ask the WFP Chad data assistant from the command line.

    python ask.py "Which regions had the highest share of poor or borderline FCS in the 2023 Annual survey?"
    python ask.py            # interactive: type questions, 'reset' to start over, 'quit' to leave

Options: --sources prints the tool calls behind each answer.
Needs an Anthropic API key (ANTHROPIC_API_KEY) or a profile from `ant auth login`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import anthropic  # noqa: E402

from wfp_agent import llm, tools  # noqa: E402
from wfp_agent.agent import MODEL, WfpAgent  # noqa: E402


def show(answer, sources: bool) -> None:
    print("\n" + (answer.text or "(No text answer from the model.)") + "\n")
    if answer.cautions:  # from the tool results, whatever the answer says
        print("Read with care:")
        for c in answer.cautions:
            print(f"  - {c}")
        print()
    g = answer.grounding
    skipped = f" {g['skipped']} not checked (whole numbers up to 12 and years)." if g.get("skipped") else ""
    if g["unverified"]:
        print("Not found in the tool results, check before use: " + ", ".join(g["unverified"]) + "." + skipped + "\n")
    if g.get("from_question"):
        print("Found only in the question, an earlier answer or the instructions, not in this question's tool results: "
              + ", ".join(g["from_question"]) + "." + ("" if g["unverified"] else skipped) + "\n")
    if g.get("unit_mismatch"):
        print("In the tool results only with another unit (a count written as a percentage, or the reverse): "
              + ", ".join(g["unit_mismatch"]) + ".\n")
    for d in g.get("direction_mismatch") or []:
        print(f"Direction contradicts the figures: the answer says it {'rose' if d['says'] == 'rise' else 'fell'}, but they "
              f"go from {d['from']} to {d['to']} (\"{d['sentence']}\").\n")
    if g.get("from_documents"):
        print("From the documents, not checked against the data: " + ", ".join(g["from_documents"]) + ".\n")
    if g.get("unit_unchecked"):
        print(f"Unit not checked for {g['unit_unchecked']} figure(s): found among values whose unit the tables do not state.\n")
    if g.get("corrected"):
        print("The answer was rewritten once after the check found a contradiction.\n")
    if g["ok"] and (g["checked"] or skipped):
        print((f"All {g['checked']} figures checked were found in the tool results." if g["checked"] else "No figure to check.")
              + skipped + "\n")
    if answer.documents_cited:
        print("Documents cited:")
        for d in answer.documents_cited:
            pages = f", p. {', '.join(map(str, d['pages']))}" if d["pages"] else ""
            print(f"  - {d['title']}. {d['organisation']}, {d['year']}{pages}. {d['url']}")
        print()
    if sources and answer.tool_calls:
        print("Sources (tool calls):")
        for c in answer.tool_calls:
            args = ", ".join(f"{k}={v!r}" for k, v in c["args"].items())
            print(f"  - {c['tool']}({args})")
    p = answer.provenance or {}
    d = p.get("data") or {}
    if p:  # what produced the answer: names, dates, hashes and versions only
        mode = "synthetic demo data" if p.get("data_mode") == "demo" else f"{p.get('data_mode', 'unknown')} data"
        print(f"Provenance: {mode}; merged file {d.get('merged_file', '?')}, tables built {str(d.get('built_at', '?'))[:10]}, "
              f"fingerprint {str(d.get('tables_fingerprint', 'not recorded'))[:12]}; assistant {p.get('agent_version')}, "
              f"commit {str(p.get('agent_commit', 'unknown'))[:7]}" + (f"; rounds {', '.join(p['rounds'])}" if p.get("rounds") else "")
              + (f"; documents: index built {str(p['documents']['built_at'])[:10]}, manifest "
                 f"{str(p['documents']['manifest_fingerprint'])[:12]}, {p['documents']['documents']} documents" if p.get("documents") else "")
              + ".")
    print(f"[{MODEL} · {answer.input_tokens:,} input / {answer.output_tokens:,} output tokens]\n")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("question", nargs="*", help="question; omit for interactive mode")
    p.add_argument("--sources", action="store_true", help="print the tool calls behind each answer")
    a = p.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # accented region names on the Windows console
    if not (tools.DATA / "indicators.csv").exists():
        print(f"Agent data not found in {tools.DATA}. Run first: python build_agent_data.py")
        return 1
    try:
        agent = WfpAgent()
    except anthropic.AnthropicError as e:
        print(f"Could not create the API client: {e}\nSet ANTHROPIC_API_KEY or run `ant auth login`.")
        return 1
    except llm.ProviderError as e:  # the provider's configuration (README, "Model provider")
        print(e)
        return 1

    def run(q: str) -> None:
        try:
            show(agent.ask(q), a.sources)
        except llm.ProviderError as e:  # a local or other model server
            print(e)
        except anthropic.AuthenticationError:
            print("Authentication failed: check ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            print("Rate limited: wait a minute and ask again.")
        except anthropic.APIConnectionError:
            print("Network error: check the internet connection.")
        except anthropic.APIStatusError as e:
            print(f"API error {e.status_code}: {e.message}")
        except TypeError as e:
            if "authentication" not in str(e):
                raise
            print("No API credentials found. Set ANTHROPIC_API_KEY (see README.md) or run `ant auth login`.")

    if a.question:
        run(" ".join(a.question))
        return 0
    print("WFP Chad data assistant. Type a question; 'reset' clears the conversation, 'quit' exits.\n")
    while True:
        try:
            q = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if q.lower() in ("quit", "exit", "q"):
            return 0
        if q.lower() == "reset":
            agent.reset()
            print("Conversation cleared.\n")
        elif q:
            run(q)


if __name__ == "__main__":
    sys.exit(main())
