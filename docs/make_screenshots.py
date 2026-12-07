"""The README screenshots, on the invented dashboard of demo/make_demo_data.py with scripted replies: real figures must
never appear here. No WFP data, no API key, no agreement file.

    python docs/make_screenshots.py

Needs the packages of requirements-dev.txt (Playwright) and Chrome, Edge or Playwright's Chromium. The figures in the
scripted answers are those the tools return on the invented dashboard, so the figure check finds them.
"""
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for p in (REPO, REPO / "web", REPO / "tests", REPO / "demo"):
    sys.path.insert(0, str(p))
# A throwaway folder for the accounts, the invented tables and the outputs: nothing here touches this computer's
# accounts or data, and the agreement file is never read.
ROOT = Path(tempfile.mkdtemp(prefix="wfp_screens_"))
for key in ("WFP_AGENT_PROVIDER", "WFP_AGENT_MODEL", "WFP_AGENT_BASE_URL", "WFP_AGENT_API_KEY_ENV"):
    os.environ.pop(key, None)
# Every reply is scripted, so no key is used. This placeholder only stops the banner from saying that the assistant
# cannot answer next to the answers it shows; it is never sent anywhere.
os.environ["ANTHROPIC_API_KEY"] = "scripted-replies-no-key"
os.environ["WFP_AGENT_STATE"] = str(ROOT / "state")
os.environ["WFP_AGREEMENT"] = str(ROOT / "no_agreement.json")

import make_demo_data  # noqa: E402
import make_demo_documents  # noqa: E402

make_demo_data.build(ROOT / "data")
os.environ["WFP_AGENT_DATA"] = str(ROOT / "data")
make_demo_documents.build(ROOT / "documents", ROOT / "document_index.sqlite")
os.environ["WFP_AGENT_DOCS_INDEX"] = str(ROOT / "document_index.sqlite")

import app as webapp  # noqa: E402
import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from scripted_model import ScriptedClient  # noqa: E402
from webutil import PASSWORD, add  # noqa: E402

from wfp_agent.agent import WfpAgent  # noqa: E402

SYNTHETIC = "**Synthetic demo data: every value here is invented.** "
CASES = {
    "food consumption": (
        [[("get_indicator", {"indicator": "fcs_pb"})],
         [("publish_result", {"result_id": "R1", "chart": "line", "x": "round", "y": "as_merged", "series": "series",
                              "title": "Poor or borderline food consumption, by season"})]],
        SYNTHETIC + "In the post-harvest rounds, the share of households with poor or borderline food consumption was "
        "36.49% in the 2018 Baseline and 46.58% in the 2023 Annual survey. The lean-season rounds (PDM) are drawn apart: "
        "compare a round with rounds of the same season. The figures are unweighted."),
    "regions": (
        [[("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"})],
         [("publish_result", {"result_id": "R1", "chart": "bar", "x": "region", "y": "value",
                              "title": "Poor or borderline food consumption by region, 2023 Annual survey"})]],
        SYNTHETIC + "In the 2023 Annual survey, Barh-El-Gazel (53.24%) and Kanem (52.52%) had the highest shares, "
        "against 46.58% for all surveyed households. Two regions are hidden: under 30 households, or hidden along with such a region."),
    "rCSIBorrow": (
        [[("trace_variable", {"variable": "rCSIBorrow"})],
         [("publish_result", {"result_id": "R1", "chart": "bar", "x": "round", "y": "pct_same",
                              "title": "rCSIBorrow: share of values unchanged from the raw files, by round"})]],
        SYNTHETIC + "`rCSIBorrow` (borrowing food, in the rCSI) was asked in every round. Compared with the raw files, "
        "every value is unchanged in seven rounds; in the 2022 PDM, the 2023 PDM and the 2023 Annual survey, only 40% "
        "are. Check the open data issues before using it for those rounds."),
}


class Router(WfpAgent):
    def __init__(self):
        super().__init__(client=ScriptedClient([]))

    def ask(self, question, on_event=None):
        key = next(k for k in CASES if k in question)
        self.client.script, self.client.answer = CASES[key]
        return super().ask(question, on_event)


def launch(p):
    for kw in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
        try:
            return p.chromium.launch(headless=True, **kw)
        except Exception:  # this browser is not installed
            continue
    raise SystemExit("No Chrome, Edge or Chromium for Playwright.")


def shoot(page, path):
    turn = page.locator(".turn").last
    turn.locator("table.data").first.wait_for(timeout=15000)
    if turn.locator(".chart").count():
        turn.locator(".chart svg").first.wait_for(timeout=15000)
    page.wait_for_timeout(600)
    turn.evaluate("e => e.scrollIntoView()")
    # A long answer pushes its chart below the fold: scroll just enough to show the whole chart.
    chart, ask = turn.locator(".chart").first, page.locator("#question").bounding_box()
    box = chart.bounding_box() if turn.locator(".chart").count() else None
    if box and box["y"] + box["height"] > ask["y"] - 24:
        page.mouse.move(ask["x"] + ask["width"] / 2, ask["y"] - 200)
        page.mouse.wheel(0, box["y"] + box["height"] - ask["y"] + 48)
        page.wait_for_timeout(400)
    page.mouse.move(0, 0)
    page.screenshot(path=path)


def main():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    acc = add(webapp.open_accounts(ROOT / "state"), email="demo@example.org", name="Demo User")
    server = uvicorn.Server(uvicorn.Config(webapp.create_app(acc, Router, ROOT / "state"), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    out = REPO / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as p:
            browser = launch(p)
            page = browser.new_context(viewport={"width": 1320, "height": 900}, device_scale_factor=2).new_page()
            page.goto(f"http://127.0.0.1:{port}")
            page.wait_for_selector("#lock:not([hidden])")
            page.fill("#email", "demo@example.org")
            page.fill("#password", PASSWORD)
            page.click("#lock button[type=submit]")
            page.locator("#examples .example").first.wait_for()
            page.mouse.move(0, 0)
            page.screenshot(path=out / "home.png")
            page.locator(".welcome-links [data-open=example]").click()
            shoot(page, out / "example.png")
            for name, question in [("trend-chart", "How has poor or borderline food consumption changed since 2018?"),
                                   ("region-ranking", "Which regions had the most poor or borderline consumption in 2023?"),
                                   ("merge-trace", "How was rCSIBorrow merged across the rounds, and what was wrong with it?")]:
                page.click("#new-chat")
                page.fill("#question", question)
                page.press("#question", "Enter")
                shoot(page, out / f"{name}.png")
            browser.close()
    finally:
        server.should_exit = True
        time.sleep(0.3)
        shutil.rmtree(ROOT, ignore_errors=True)
    print(f"Screenshots written to {out}")


if __name__ == "__main__":
    main()
