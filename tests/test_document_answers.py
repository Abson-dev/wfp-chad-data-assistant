"""An answer that uses the reference documents: its figures from the documents are shown apart from the data's, the
documents it cites are listed with their source, and its provenance names the version of the document index."""
from scripted_model import ScriptedClient
from webutil import scripted, signed_in, sse

import ask
from wfp_agent import documents, grounding, tools
from wfp_agent.agent import WfpAgent

CITE = ("According to WFP 2008, Food consumption analysis, p. 2, a household with a score from 0 to 21 has poor food "
        "consumption and one from 21.5 to 35 borderline consumption.")
SEARCH = [("search_documents", {"query": "food consumption score thresholds"})]


def answer(script, text):
    return WfpAgent(client=ScriptedClient(script, text)).ask("question")


# ---- The figure check --------------------------------------------------------------------------------------------

def test_a_figure_found_only_in_a_document_is_shown_apart():
    g = grounding.check("Poor below 21.5; 41.2% in the data; 77.7 from nowhere.", ["fcs_pb (%)\n41.2"],
                        documents=["borderline from 21.5 to 35"])
    assert g["from_documents"] == ["21.5"] and g["documents_checked"] == 1
    assert g["unverified"] == ["77.7"] and g["checked"] == 3
    # A figure in the data and in a document is a verified figure of the data.
    g = grounding.check("It is 41.2.", ["value\n41.2"], documents=["41.2"])
    assert g["ok"] and g["from_documents"] == []
    # A document's figure alone is not an error.
    g = grounding.check("Poor below 21.5.", [], documents=["from 21.5 to 35"])
    assert g["ok"] and g["from_documents"] == ["21.5"]
    # Without documents, the check is as before.
    assert grounding.check("Poor below 21.5.", [])["unverified"] == ["21.5"]


def test_the_agent_checks_document_figures_apart_and_lists_the_documents_cited():
    a = answer([SEARCH], CITE)
    g = a.grounding
    assert set(g["from_documents"]) == {"21", "21.5", "35"} and not g["unverified"] and g["ok"]
    assert [d["doc_id"] for d in a.documents_cited] == ["wfp-063"]
    d = a.documents_cited[0]
    assert d["pages"] == [2] and d["year"] == 2008 and d["url"] == "https://example.org/fixture/fcs.pdf"
    assert d["organisation"] == "World Food Programme (WFP), VAM" and d["title"].startswith("Food consumption analysis")
    assert any("food consumption score (FCS)" in o for o in a.tool_outputs)


def test_data_figures_and_document_figures_together():
    a = answer([[("get_indicator", {"indicator": "fcs_pb", "rounds": "R10"}), *SEARCH]], CITE + " Survey figure: 999.9%.")
    assert "999.9" in a.grounding["unverified"] and "21.5" in a.grounding["from_documents"]


def test_which_documents_count_as_cited():
    hits = [{"doc_id": "wfp-085", "title": "Cadre Harmonise Manual Version 2.0: Identification and analysis", "page": 2,
             "organisation": "CILSS and partners", "year": 2019, "url": "https://example.org/ch", "licence": "not stated"},
            {"doc_id": "wfp-071", "title": "Approche consolidée du PAM pour le compte-rendu des indicateurs (CARI)", "page": 2,
             "organisation": "Programme alimentaire mondial (PAM)", "year": 2014, "url": "", "licence": ""}]
    assert [d["doc_id"] for d in documents.cited("Selon le CILSS 2019, p. 2, une zone...", hits)] == ["wfp-085"]
    assert documents.cited("Selon le CILSS 2019, une zone...", hits) == []  # no page of a passage returned
    assert documents.cited("The Cadre Harmonise Manual Version 2.0 says so.", hits)[0]["pages"] == []
    assert [d["doc_id"] for d in documents.cited("Selon le WFP 2014 (pp. 1-3)...", hits)] == ["wfp-071"]  # WFP is PAM
    assert [d["doc_id"] for d in documents.cited("See wfp-071.", hits)] == ["wfp-071"]
    assert documents.cited("No document covers this point.", hits) == []
    assert documents.pages_said("p. 12, pp. 3-4 and page 9") == {12, 3, 4, 9}


def test_provenance_names_the_document_index():
    a = answer([SEARCH], CITE)
    docs = a.provenance["documents"]
    assert docs["documents"] == 5 and len(docs["manifest_fingerprint"]) == 64 and docs["built_at"].startswith("20")


def test_without_an_index_nothing_is_cited_and_provenance_says_none(monkeypatch, tmp_path):
    monkeypatch.setenv("WFP_AGENT_DOCS_INDEX", str(tmp_path / "none.sqlite"))
    a = answer([SEARCH], CITE)
    assert a.documents_cited == [] and a.provenance["documents"] is None
    assert a.grounding["from_documents"] == [] and {"21.5", "35"} <= set(a.grounding["unverified"]) and not a.grounding["ok"]


# ---- Where the reader sees it ------------------------------------------------------------------------------------

def test_the_web_app_keeps_the_documents_cited(tmp_path):
    c = signed_in(tmp_path, scripted([SEARCH], CITE))
    events = sse(c.post("/api/chat/stream", json={"question": "thresholds?"}))
    turn = c.get(f"/api/chats/{events[-1]['chat_id']}").json()["turns"][0]
    assert turn["documents_cited"][0]["doc_id"] == "wfp-063" and turn["grounding"]["from_documents"]
    assert turn["provenance"]["documents"]["documents"] == 5


def test_ask_prints_the_documents_cited(capsys):
    ask.show(answer([SEARCH], CITE), sources=False)
    out = capsys.readouterr().out
    assert "Documents cited:\n  - Food consumption analysis" in out and "World Food Programme (WFP), VAM, 2008, p. 2." in out
    assert "From the documents, not checked against the data: 21, 21.5, 35." in out
    assert "documents: index built" in out and "5 documents" in out


def test_document_outputs_are_not_data_sources():
    tools.search_documents.call({"query": "food consumption score thresholds"})
    assert tools.DOC_OUTPUTS and not tools.OUTPUTS
