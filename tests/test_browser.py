"""The browser client in real Chrome, under the production Content-Security-Policy, with scripted model replies.
Skipped when Playwright or Chrome is not available."""
import json
import re
import socket
import tempfile
import threading
import time
from pathlib import Path

import app as webapp
import pytest
import uvicorn
from scripted_model import ScriptedClient
from webutil import PASSWORD, add

from wfp_agent.agent import WfpAgent

sync_api = pytest.importorskip("playwright.sync_api")

CASES = {
    "merged": ([[("trace_variable", {"variable": "HHHSex"})], [("publish_result", {"result_id": "R1", "title": "How HHHSex was merged"})]],
               "**Merged cleanly.** See `HHHSex`.\n\n- First point\n- Second point\n\n| Check | Result |\n| --- | --- |\n| Mismatches | 0 |"),
    "trend": ([[("get_indicator", {"indicator": "lcs_em"})],
               [("publish_result", {"result_id": "R1", "chart": "line", "x": "round", "y": "as_merged", "series": "series",
                                    "note": "Hollow: flagged for a known defect."})]],
              "Line."),
    "rank": ([[("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"})],
              [("publish_result", {"result_id": "R1", "chart": "bar", "x": "region", "y": "value"})]], "Bars."),
    "relate": ([[("relate_indicators", {"indicator_x": "fcs_pb", "indicator_y": "rcsi_mean", "round_id": "R10"})],
                [("publish_result", {"result_id": "R1", "chart": "scatter", "x": "fcs_pb", "y": "rcsi_mean"})]], "Scatter."),
    "map": ([[("get_indicator", {"indicator": "fcs_pb", "breakdown": "region"})],
             [("publish_result", {"result_id": "R1", "chart": "heatmap", "x": "round", "y": "group", "series": "as_merged"})]], "Heatmap."),
    "invented": ([[("list_rounds", {})]], "17,255 households in all, and 987.6 elsewhere."),
    # Two tables, none published, and an answer that drops the cautions: the server still shows them.
    "caveat": ([[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})],
                [("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"})]], "It rose."),
    # Tools with cautions, then no text at all: the table and the cautions still show.
    "silent": ([[("compare_rounds", {"indicator": "fcs_pb", "round_a": "R09", "round_b": "R10"})]], ""),
    "few": ([[("list_rounds", {})]], "In 2023, 3 regions."),
    # A stated change whose direction word contradicts its two figures.
    "direction": ([[("list_rounds", {})]], "It rose from 45.2% to 38.1%."),
    # An answer from a reference document: its figures shown apart, the document listed with a link to its source.
    "docs": ([[("search_documents", {"query": "food consumption score thresholds"})]],
             "According to WFP 2008, Food consumption analysis, p. 2, poor consumption is a score up to 21."),
    "attack": ([], "<img src=x onerror=\"window.INJECTED=1\"> <script>window.INJECTED=1</script> **plain**"),
}


class Router(WfpAgent):
    def __init__(self):
        super().__init__(client=ScriptedClient([]))

    def ask(self, question, on_event=None):
        # A follow-up question names no case: it gets the plain answer of "few".
        key = next((k for k in CASES if k in question), "few")
        self.client.script, self.client.answer = CASES[key]
        return super().ask(question, on_event)


def serve(must_change=False):
    """A server with its own accounts in a temporary folder, and one account (ana@example.org)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    state = Path(tempfile.mkdtemp(prefix="wfp_browser_"))
    acc = add(webapp.open_accounts(state), must_change=must_change)
    server = uvicorn.Server(uvicorn.Config(webapp.create_app(acc, Router, state), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return server, f"http://127.0.0.1:{port}"
        time.sleep(0.05)
    raise RuntimeError("server did not start")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception as e:  # no Chrome on this machine
            pytest.skip(f"Chrome not available: {e}")
        yield b
        b.close()


@pytest.fixture
def page(browser):
    server, url = serve()
    context = browser.new_context(accept_downloads=True, viewport={"width": 1280, "height": 900})
    p = context.new_page()
    p.problems, p.outside = [], []
    p.on("pageerror", lambda e: p.problems.append(str(e)))
    p.on("console", lambda m: p.problems.append(m.text) if m.type == "error" else None)
    p.on("request", lambda r: p.outside.append(r.url) if not r.url.startswith((url, "data:", "blob:")) else None)
    p.goto(url)
    sign_in(p)
    yield p
    context.close()
    server.should_exit = True


def sign_in(p, password=PASSWORD):
    p.wait_for_selector("#lock:not([hidden])")
    p.fill("#email", "ana@example.org")
    p.fill("#password", password)
    p.click("#lock button[type=submit]")


def ask(p, question):
    turns = p.locator(".turn .a").count()
    p.fill("#question", question)
    p.press("#question", "Enter")
    # Not wait_for_function: it polls with eval, which the app's Content-Security-Policy rightly blocks.
    p.locator(".turn .a").nth(turns).wait_for(timeout=15000)
    return p.locator(".turn").last


def test_home_page_shows_examples_and_the_synthetic_label(page):
    page.wait_for_selector("#app:not([hidden])")
    assert page.locator(".example").count() == 4
    assert "Ana Test" in page.locator("#who").text_content()
    assert page.locator("#welcome").is_visible()
    if "SYNTHETIC" in (page.locator("#banner").text_content() or ""):
        assert "households" in page.locator("#kicker").text_content()


@pytest.mark.parametrize(("question", "rows"), [("trend", 10), ("rank", None), ("relate", None), ("map", None)])
def test_every_chart_type_draws(page, question, rows):
    turn = ask(page, question)
    turn.locator(".chart svg").first.wait_for(timeout=10000)
    if rows:
        assert turn.locator("table.data tbody tr").count() == rows
    assert not page.problems and not page.outside


def test_answer_text_is_rendered_safely(page):
    turn = ask(page, "attack")
    assert turn.locator(".answer-text img, .answer-text script").count() == 0
    assert "<img" in turn.locator(".answer-text").text_content()
    assert turn.locator(".answer-text strong").text_content() == "plain"
    assert page.evaluate("window.INJECTED") is None


def test_table_filter_sort_and_csv(page):
    turn = ask(page, "merged")
    assert turn.locator(".answer-text table.md").count() == 1 and turn.locator(".answer-text code").text_content() == "HHHSex"
    total = turn.locator("table.data tbody tr").count()
    turn.locator(".table-bar input").fill("2018 Baseline")
    assert turn.locator("table.data tbody tr").count() == 1 < total
    with page.expect_download() as d:
        turn.locator(".table-bar .small").click()
    assert d.value.suggested_filename.endswith(".csv")
    text = Path(d.value.path()).read_text(encoding="utf-8-sig")
    assert text.count("\n") == 1 and "2018 Baseline" in text


def test_result_links_back_to_the_dashboard(page):
    turn = ask(page, "merged")
    link = turn.locator(".dashboard-link a")
    assert link.count() == 1 and "#page=crosswalk" in link.get_attribute("href") and link.get_attribute("rel") == "noopener"


def test_sources_list_the_tool_calls(page):
    turn = ask(page, "merged")
    turn.locator(".sources summary").click()
    assert "trace_variable" in turn.locator(".sources").text_content()
    assert page.locator("#tool-count").text_content() == "2"


def test_the_check_of_the_figures_and_the_trace(page):
    turn = ask(page, "invented")
    warn = turn.locator(".grounding.warn")
    # 987.6 is found nowhere; 17,255 only in the instructions, which are not a source: reported apart.
    text = warn.text_content()
    assert warn.count() == 1 and "Not found in the tool results, check before use: 987.6." in text
    assert "Found only in the question, an earlier answer or the instructions" in text and text.endswith("17,255.")
    with page.expect_download() as d:
        turn.locator("button.trace").click()
    trace = json.loads(Path(d.value.path()).read_text(encoding="utf-8-sig"))
    assert trace["grounding"]["unverified"] == ["987.6"] and trace["grounding"]["from_question"] == ["17,255"]
    assert trace["tool_calls"][0]["tool"] == "list_rounds"
    assert trace["tool_outputs"][0].startswith("result_id:") and trace["provenance"]["model"]
    assert not page.problems and not page.outside


def test_the_cautions_of_the_tools_show_under_an_unpublished_answer(page):
    turn = ask(page, "caveat")
    assert turn.locator(".result").count() == 0 and turn.locator(".answer-text").text_content() == "It rose."
    box = turn.locator(".cautions")
    assert box.count() == 1 and box.is_visible()
    text = box.text_content()
    assert "Different series" in text and "no significance test" in text and "fewer than 30 households" in text
    assert box.locator("li").count() == len(set(t.strip() for t in box.locator("li").all_text_contents()))
    with page.expect_download() as d:
        turn.locator("button.trace").click()
    trace = json.loads(Path(d.value.path()).read_text(encoding="utf-8-sig"))
    assert any("Different series" in c for c in trace["cautions"])
    assert not page.problems and not page.outside


def test_an_answer_with_no_text_still_shows_its_table_and_cautions(page):
    turn = ask(page, "silent")
    assert turn.locator(".error").count() == 0
    assert turn.locator(".answer-text").text_content() == "No text answer from the model."
    assert turn.locator(".result table").count() == 1
    assert "Different series" in turn.locator(".cautions").text_content()
    assert not page.problems and not page.outside


def test_the_check_says_how_many_figures_were_not_checked(page):
    turn = ask(page, "few")
    assert turn.locator(".grounding.ok").text_content() == "No figure to check in this answer. 2 not checked (whole numbers up to 12 and years)."


def test_the_answer_and_its_table_show_where_they_come_from(page):
    turn = ask(page, "trend")
    answer = turn.locator(".a > .provenance").text_content()
    assert answer.startswith("Provenance.") and "Synthetic demo data" in answer and "Assistant: version" in answer
    assert "fingerprint" in answer and "Rounds: R01" in answer
    table = turn.locator(".result .provenance").text_content()
    assert table.startswith("Source. get_indicator (indicator=lcs_em, breakdown=national).") and "Rounds: R01" in table
    assert "Coverage and notes:" in table and "SYNTHETIC" in table
    assert not page.problems and not page.outside


def test_the_check_shows_a_direction_that_contradicts_the_figures(page):
    turn = ask(page, "direction")
    text = turn.locator(".grounding.warn").text_content()
    assert "Direction contradicts the figures: the answer says it rose, but they go from 45.2 to 38.1" in text
    assert "It rose from 45.2% to 38.1%." in text
    assert not page.problems and not page.outside


def test_an_answer_without_cautions_shows_no_caution_box(page):
    turn = ask(page, "attack")
    assert turn.locator(".cautions").count() == 0


def test_the_welcome_page_warns_and_opens_the_example(page):
    assert "not forecasts" in page.locator(".caution").text_content()
    page.locator(".welcome-links [data-open=example]").click()
    turn = page.locator(".turn").last
    turn.locator(".chart svg").first.wait_for(timeout=10000)
    assert turn.locator(".example-tag").count() == 1 and turn.locator(".grounding.ok").count() == 1
    assert page.locator(".history li").count() == 1 and page.locator("#tool-count").text_content() == "2"
    assert not page.problems and not page.outside


def test_how_it_works_and_rounds_pages(page):
    page.locator(".side-nav [data-open=how]").click()
    page.locator("#info-body h2").wait_for()
    assert page.locator("#info-body h2").text_content() == "How it works" and page.locator("#welcome").is_hidden()
    assert page.locator("#info-body [data-fill=merged_file]").text_content().endswith(".dta")
    page.locator(".side-nav [data-open=rounds]").click()
    page.locator("#info-body table").wait_for()
    assert page.locator("#info-body tbody tr").count() == 10 and "profile_indicator" in page.locator("#info-body").text_content()
    assert "Assistant version" in page.locator("#info-body").text_content() and "Fingerprint of the tables" in page.locator("#info-body").text_content()
    page.click("#info-back")
    assert page.locator("#info").is_hidden() and page.locator("#welcome").is_visible()
    assert not page.problems and not page.outside


def test_feedback_on_an_answer(page):
    turn = ask(page, "merged")
    turn.locator(".feedback .rate").nth(1).click()
    turn.locator(".feedback textarea").fill("The flag is missing.")
    turn.locator(".feedback .small").click()
    page.locator(".feedback .muted").wait_for()
    assert "saved" in turn.locator(".feedback").text_content()
    assert re.match(r"Questions today: [1-9]\d* of \d+", page.locator("#usage").text_content())


def test_history_survives_a_reload(page):
    ask(page, "merged")
    assert page.locator(".history li").count() == 1
    page.reload()
    page.wait_for_selector(".history li")
    page.locator(".history li button").first.click()
    # The chat comes from the server: wait for it before counting.
    page.locator(".turn").first.wait_for()
    assert page.locator(".turn").count() == 1


def test_new_chat_starts_empty(page):
    ask(page, "merged")
    page.click("#new-chat")
    assert page.locator(".turn").count() == 0 and page.locator("#welcome").is_visible()


def test_no_horizontal_scroll_on_a_phone(page):
    page.set_viewport_size({"width": 390, "height": 800})
    ask(page, "trend")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_sign_in_a_temporary_password_and_sign_out(browser):
    server, url = serve(must_change=True)
    context = browser.new_context()
    p = context.new_page()
    p.goto(url)
    sign_in(p, password="wrong-password")
    p.locator("#lock-error:not(:empty)").wait_for()
    assert not p.locator("#app").is_visible()
    sign_in(p)
    p.wait_for_selector("#change:not([hidden])")
    assert p.locator("#change-cancel").is_hidden() and not p.locator("#app").is_visible()
    p.fill("#pw-current", PASSWORD)
    p.fill("#pw-new", "A-much-better-pass-7")
    p.fill("#pw-again", "A-different-pass-8")
    p.click("#change button[type=submit]")
    assert "differ" in p.locator("#change-error").text_content()
    p.fill("#pw-again", "A-much-better-pass-7")
    p.click("#change button[type=submit]")
    p.wait_for_selector("#app:not([hidden])")
    p.click("#sign-out")
    p.wait_for_selector("#lock:not([hidden])")
    assert p.locator(".turn").count() == 0
    context.close()
    server.should_exit = True


def test_the_logo_shows_on_the_sign_in_card_and_in_the_sidebar(browser):
    server, url = serve()
    context = browser.new_context()
    p = context.new_page()
    problems = []
    p.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    p.goto(url)
    p.wait_for_selector("#lock:not([hidden])")
    drawn = "img => img.complete && img.naturalWidth > 0"
    assert p.locator(".lock-logo").evaluate(drawn)
    sign_in(p)
    p.wait_for_selector("#app:not([hidden])")
    logo = p.locator(".brand-logo")
    assert logo.evaluate(drawn) and logo.bounding_box()["width"] == 32
    assert not problems  # nothing refused by the Content-Security-Policy
    context.close()
    server.should_exit = True


def test_chats_come_back_after_signing_in_again(page):
    ask(page, "merged")
    page.click("#sign-out")
    sign_in(page)
    page.wait_for_selector(".history li")
    page.locator(".history li button").first.click()
    page.locator(".turn").first.wait_for()
    assert page.locator(".turn").count() == 1 and not page.problems


def test_the_documents_cited_show_under_the_answer_with_their_source(page):
    turn = ask(page, "docs")
    box = turn.locator(".documents-cited")
    assert box.count() == 1 and box.locator(".documents-title").text_content() == "Documents cited"
    item = box.locator("li").first.text_content()
    assert item.startswith("Food consumption analysis") and item.endswith(". World Food Programme (WFP), VAM, 2008, p. 2.")
    link = box.locator("a").first
    assert link.get_attribute("href") == "https://example.org/fixture/fcs.pdf" and link.get_attribute("rel") == "noopener noreferrer"
    assert "From the documents, not checked against the data: 21." in turn.locator(".grounding").text_content()
    assert "Documents: index built" in turn.locator(".a > .provenance").text_content()
    with page.expect_download() as d:
        turn.locator("button.trace").click()
    trace = json.loads(Path(d.value.path()).read_text(encoding="utf-8-sig"))
    assert trace["documents_cited"][0]["doc_id"] == "wfp-063"
    assert not page.problems and not page.outside


def test_the_report_is_one_standalone_file_with_the_chart_and_everything_under_the_answer(page, browser):
    turn = ask(page, "trend")
    turn.locator(".chart svg").first.wait_for(timeout=10000)
    with page.expect_download() as d:
        turn.locator("button.report").click()
    assert re.fullmatch(r"wfp-chad-answer-\d{4}-\d{2}-\d{2}-1\.html", d.value.suggested_filename)
    path = Path(d.value.path())
    html = path.read_text(encoding="utf-8-sig")
    assert '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">' in html
    assert "<script" not in html.lower() and "<svg" in html and "SYNTHETIC DEMO DATA" in html
    for part in ("Question", "trend", "Read with care", "Provenance.", "Source. </strong><code>get_indicator</code>", "Tool calls (2)", "publish_result"):
        assert part in html, part
    assert html.count("<tr>") == 11  # the header and the 10 rounds
    # Opened from the disk, it shows the chart and runs nothing.
    context = browser.new_context()
    offline = context.new_page()
    problems = []
    offline.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    offline.goto(_copy_html(path).as_uri())
    assert offline.locator("svg").count() >= 1 and offline.locator(".banner").is_visible()
    assert offline.evaluate("document.scripts.length") == 0 and not problems
    context.close()
    assert not page.problems and not page.outside


def _copy_html(path):
    target = Path(tempfile.mkdtemp(prefix="wfp_report_")) / "report.html"
    target.write_bytes(path.read_bytes())
    return target


def test_the_report_escapes_what_the_model_wrote(page):
    turn = ask(page, "attack")
    with page.expect_download() as d:
        turn.locator("button.report").click()
    html = Path(d.value.path()).read_text(encoding="utf-8-sig")
    assert "<img" not in html and "&lt;img src=x onerror" in html and "<script" not in html.lower()
    assert "<strong>plain</strong>" in html


def test_follow_up_questions_show_as_buttons_that_ask_them(page):
    turn = ask(page, "rank")
    buttons = turn.locator(".followups button.followup")
    assert 2 <= buttons.count() <= 3
    first = buttons.first.text_content()
    assert first.startswith("How did ") and first.endswith(" across the rounds?")
    buttons.first.click()
    page.locator(".turn .a").nth(1).wait_for(timeout=15000)
    assert page.locator(".turn").last.locator(".q").text_content() == first and page.locator("#question").input_value() == ""
    assert not page.problems and not page.outside


def test_at_opens_the_places_and_the_keyboard_picks_one(page):
    page.wait_for_selector("#app:not([hidden])")
    box = page.locator("#question")
    box.press_sequentially("few @GUE")
    options = page.locator("#place-list li")
    options.first.wait_for()
    assert options.count() == 1 and options.first.locator(".place-name").text_content() == "Guéra"  # accents ignored
    box.press("Escape")
    assert page.locator("#place-list").is_hidden() and box.input_value() == "few @GUE"
    box.fill("")
    box.press_sequentially("few @a")
    options.first.wait_for()
    assert options.count() > 2 and box.get_attribute("aria-expanded") == "true"
    second = options.nth(1).locator(".place-name").text_content()
    box.press("ArrowDown")
    assert options.nth(1).get_attribute("aria-selected") == "true"
    box.press("Enter")  # picks the place, does not send
    assert page.locator(".turn").count() == 0 and page.locator("#place-list").is_hidden()
    assert box.input_value() == f"few {second} " and second in page.locator("#place-chip").text_content()
    page.locator("#place-chip button").click()
    assert page.locator("#place-chip").is_hidden()
    box.fill("few ")
    box.press_sequentially("@la")
    options.first.wait_for()
    box.press("Tab")
    assert "Lac" in page.locator("#place-chip").text_content()
    box.press("Enter")
    page.locator(".turn .a").first.wait_for(timeout=15000)
    turn = page.locator(".turn").last
    assert turn.locator(".q").text_content() == "few Lac" and turn.locator(".place-tag").text_content() == "Place selected: Lac (region)"
    assert page.locator("#place-chip").is_hidden()
    assert not page.problems and not page.outside
