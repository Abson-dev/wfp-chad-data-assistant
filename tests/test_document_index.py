"""The index of the reference documents (build_document_index.py, wfp_agent/documents.py), on the fixture library of
demo/make_demo_documents.py: invented text, minimal PDFs written by hand, no real document."""
import contextlib
import sqlite3
import subprocess

import make_demo_documents as fixture
import pytest

import build_document_index
from wfp_agent import documents


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("library")
    stats = fixture.build(folder, folder / "index.sqlite")
    return folder, folder / "index.sqlite", stats


def rows(index, sql, *args):
    # A sqlite3 connection used as a context manager is not closed; close it, or Windows cannot replace the file.
    with contextlib.closing(sqlite3.connect(index)) as c:
        return c.execute(sql, args).fetchall()


def test_the_build_indexes_pdf_and_text_documents_and_lists_what_it_skips(built):
    _, index, s = built
    assert s["in_manifest"] == 9 and s["documents"] == 7
    assert dict(s["skipped"]) == {"fixture-902": "no text layer (scanned images?)", "fixture-903": "file missing"}
    # The PDFs written by hand are read with pypdf, page by page.
    text = " ".join(t for (t,) in rows(index, "SELECT text FROM passages WHERE doc_id = 'wfp-063' AND page = 2"))
    assert "borderline food consumption from 21.5 to 35" in text
    # The whole text of each page is kept too, to read pages (read_document).
    (page,) = rows(index, "SELECT text FROM pages WHERE doc_id = 'wfp-063' AND page = 2")[0]
    assert "from 21.5 to 35" in page and "28 and 42" in page
    status = dict(rows(index, "SELECT doc_id, status FROM documents"))
    assert status["wfp-063"] == "indexed" and status["fixture-902"] == "skipped"


def test_the_index_records_its_version(built):
    folder, index, s = built
    info = documents.index_info(index)
    assert info["documents"] == 7 and info["passages"] == s["passages"] > 0
    assert info["manifest_fingerprint"] == documents.manifest_fingerprint(folder / "manifest.csv")
    assert info["built_at"].startswith("20")
    assert documents.index_info(folder / "nothing.sqlite") is None


def test_accents_and_case_do_not_matter(built):
    _, index, _ = built
    for q in ("periode soudure", "PÉRIODE Soudure", "menages"):
        assert rows(index, "SELECT doc_id FROM passages WHERE passages MATCH ?", q) == [("wfp-071",)], q


def test_a_second_build_gives_the_same_index(built, tmp_path):
    folder, index, _ = built
    again = tmp_path / "again.sqlite"
    documents.build_index(folder / "manifest.csv", folder / "files", again, log=lambda *_: None)
    query = "SELECT * FROM passages ORDER BY doc_id, page, text"
    assert rows(index, query) == rows(again, query)
    assert rows(index, "SELECT * FROM documents ORDER BY doc_id") == rows(again, "SELECT * FROM documents ORDER BY doc_id")
    # Built again in the same place: the old index is replaced, not added to.
    documents.build_index(folder / "manifest.csv", folder / "files", again, log=lambda *_: None)
    assert rows(index, query) == rows(again, query)


def test_the_fingerprint_ignores_line_endings(tmp_path):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_bytes(b"id,file\nx,y.pdf\n")
    b.write_bytes(b"id,file\r\nx,y.pdf\r\n")
    assert documents.manifest_fingerprint(a) == documents.manifest_fingerprint(b)
    b.write_bytes(b"id,file\r\nx,z.pdf\r\n")
    assert documents.manifest_fingerprint(a) != documents.manifest_fingerprint(b)


def test_an_encrypted_pdf_is_skipped_with_its_reason(tmp_path):
    from pypdf import PdfReader, PdfWriter

    plain = tmp_path / "plain.pdf"
    plain.write_bytes(fixture.minimal_pdf(["Some text that is long enough to be a page of a real document."]))
    w = PdfWriter()
    for page in PdfReader(str(plain)).pages:
        w.add_page(page)
    w.encrypt(user_password="secret", owner_password="owner", algorithm="RC4-128")
    with open(tmp_path / "locked.pdf", "wb") as f:
        w.write(f)
    pages, problem = documents.extract_pages(tmp_path / "locked.pdf")
    assert pages == [] and problem.startswith("encrypted")
    assert documents.extract_pages(plain)[1] == ""
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 not really")
    assert documents.extract_pages(tmp_path / "broken.pdf")[1].startswith("unreadable")


def test_text_is_cleaned_and_cut_into_passages_within_a_page():
    assert documents.clean_text("resi-\nlience  of\tthe ﬁeld\x00") == "resilience of the field"
    text = " ".join(f"Sentence number {i} says something about the lean season in Chad." for i in range(120))
    parts = documents.split_passages(text)
    assert len(parts) > 3 and all(len(p) <= documents.MOST for p in parts)
    assert all(len(p) >= 800 for p in parts[:-1])
    # A small overlap: each passage starts inside the previous one, on a word.
    for a, b in zip(parts, parts[1:], strict=False):
        assert b[:30] in a and b[0].isalpha()
    assert documents.split_passages("short page") == ["short page"] and documents.split_passages("") == []


def test_the_index_is_written_out_of_the_repository_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("WFP_AGENT_DOCS_INDEX", raising=False)
    monkeypatch.setenv("WFP_AGENT_STATE", str(tmp_path))
    assert documents.index_path() == tmp_path / "document_index.sqlite"
    monkeypatch.setenv("WFP_AGENT_DOCS_INDEX", str(tmp_path / "x.sqlite"))
    assert documents.index_path() == tmp_path / "x.sqlite"


def test_the_command_line_builds_the_index(tmp_path, capsys):
    fixture.write_fixture(tmp_path / "lib")
    assert build_document_index.main(["--docs", str(tmp_path / "lib"), "--index", str(tmp_path / "i.sqlite")]) == 0
    out = capsys.readouterr().out
    assert "7 of 9 documents indexed" in out and "fixture-903: file missing" in out
    with pytest.raises(SystemExit):
        build_document_index.main(["--docs", str(tmp_path / "none"), "--index", str(tmp_path / "j.sqlite")])


def test_no_pdf_index_or_extracted_text_is_in_the_repository():
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=documents.AGENT_DIR, capture_output=True, text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    assert not [f for f in tracked if f.lower().endswith((".pdf", ".sqlite", ".db"))]
    assert {f for f in tracked if f.startswith("references/")} <= {"references/manifest.csv", "references/synonyms.csv"}
