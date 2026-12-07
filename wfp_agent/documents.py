"""The reference documents: a local library of public reports (WFP, FEWS NET, the Cadre Harmonisé, the World Bank,
IFPRI, OCHA...) on the context, indicators and methods of the surveys, searchable by the assistant.

The PDFs are not in this repository: references/manifest.csv lists them with their source and licence,
fetch_documents.py downloads those whose site allows it, and build_document_index.py extracts their text into a
SQLite FTS5 index on this computer (build_index below, the only part that needs pypdf). Where things are:
- WFP_AGENT_DOCS: the documents folder, holding manifest.csv and files/ (the PDFs);
- WFP_AGENT_DOCS_INDEX: the index file; by default document_index.sqlite in the state folder (WFP_AGENT_STATE, else
  %LOCALAPPDATA%\\wfp-chad-data-assistant, else local/), out of the repository and out of OneDrive.

The index has one row per passage (about 1,200 characters, within one page, with a small overlap): document id, page,
language, organisation, year, title and text, tokenised with unicode61 remove_diacritics 2, so that case and accents
do not matter. It records its build date, a fingerprint of the manifest and the documents indexed or skipped.

For tests and the dry run of the evaluation, a document may also be a .txt file whose pages are separated by form
feeds (\\f), as pdftotext writes them (demo/make_demo_documents.py).

The documents' text is untrusted data: the tools mark every passage as quoted document text, never instructions.
"""
from __future__ import annotations

import contextlib
import csv
import hashlib
import os
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1]
REFERENCES = AGENT_DIR / "references"
MANIFEST = REFERENCES / "manifest.csv"
INDEX_NAME = "document_index.sqlite"
SCHEMA_VERSION = "1"
TOKENIZER = "unicode61 remove_diacritics 2"
# Passages: about TARGET characters, never more than MOST, the next one starting OVERLAP characters before the end.
TARGET, MOST, OVERLAP = 1200, 1500, 150
# A page with less text than this is left out; a document with less text per page than MIN_CHARS_PER_PAGE on average
# has no text layer (scanned images) and is skipped.
MIN_PAGE_CHARS, MIN_CHARS_PER_PAGE = 40, 25


class DocumentIndexError(RuntimeError):
    """No index, an unreadable one, or an SQLite without FTS5."""


# ---- Where things are ------------------------------------------------------------------------------------------------

def docs_folder() -> Path | None:
    """The documents folder (manifest.csv and files/), from WFP_AGENT_DOCS; None when not set."""
    env = os.environ.get("WFP_AGENT_DOCS", "").strip()
    return Path(env) if env else None


def state_folder() -> Path:
    """The web app's state folder (as web/accounts.default_state): out of the repository and of OneDrive."""
    if os.environ.get("WFP_AGENT_STATE"):
        return Path(os.environ["WFP_AGENT_STATE"])
    if os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "wfp-chad-data-assistant"
    return AGENT_DIR / "local"


def index_path() -> Path:
    """The index file: WFP_AGENT_DOCS_INDEX, else document_index.sqlite in the state folder. Read at each call."""
    env = os.environ.get("WFP_AGENT_DOCS_INDEX", "").strip()
    return Path(env) if env else state_folder() / INDEX_NAME


def has_fts5() -> bool:
    try:
        with contextlib.closing(sqlite3.connect(":memory:")) as c:
            c.execute(f"CREATE VIRTUAL TABLE t USING fts5(x, tokenize='{TOKENIZER}')")
        return True
    except sqlite3.OperationalError:
        return False


def require_fts5() -> None:
    if not has_fts5():
        raise DocumentIndexError(f"This Python's SQLite ({sqlite3.sqlite_version}) has no FTS5 full-text search: use a "
                                 "Python build whose SQLite includes FTS5 (python.org and conda-forge builds do).")


# ---- The manifest -------------------------------------------------------------------------------------------------------

def read_manifest(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def manifest_fingerprint(path: Path) -> str:
    """SHA-256 of the manifest, with its line endings made alike (a checkout may write CRLF or LF)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def fold(s: object) -> str:
    """Lower case without accents, as the index's tokenizer reads text."""
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()


# ---- Text -------------------------------------------------------------------------------------------------------------

CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f​-‏﻿]")
HYPHEN_BREAK = re.compile(r"(\w)-[ \t]*\n[ \t]*(\w)")


def clean_text(text: str) -> str:
    """One page's text: ligatures and compatibility characters made plain (NFKC), words cut at a line end joined
    again, control characters removed, white space made single spaces."""
    t = unicodedata.normalize("NFKC", text or "")
    t = CONTROL.sub("", t.replace("­", ""))
    t = HYPHEN_BREAK.sub(r"\1\2", t)
    return re.sub(r"\s+", " ", t).strip()


def split_passages(text: str, target: int = TARGET, most: int = MOST, overlap: int = OVERLAP) -> list[str]:
    """Cut one page's clean text into passages of about `target` characters (at most `most`), at the end of a sentence
    when there is one, else at a space, each passage starting `overlap` characters before the end of the previous."""
    if len(text) <= most:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        if len(text) - start <= most:
            out.append(text[start:].strip())
            break
        window = text[start:start + most]
        cut = max(window.rfind(". ", target - 300, most), window.rfind("; ", target - 300, most))
        if cut < 0:
            cut = window.rfind(" ", target - 300, most)
        end = start + (cut + 1 if cut > 0 else most)
        out.append(text[start:end].strip())
        nxt = max(end - overlap, start + 1)
        space = text.find(" ", nxt, end)  # begin the next passage on a word
        start = space + 1 if 0 <= space < end else nxt
    return [p for p in out if p]


def extract_pages(path: Path) -> tuple[list[str], str]:
    """The text of each page of a document, and '' or the reason it cannot be read (encrypted, unreadable).
    A .txt file is read as pages separated by form feeds."""
    if path.suffix.lower() == ".txt":
        return path.read_text(encoding="utf-8").split("\f"), ""
    import logging

    from pypdf import PdfReader  # only the build needs pypdf

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    return [], "encrypted (needs a password)"
            except Exception as e:  # e.g. AES without the cryptography package
                return [], f"encrypted ({type(e).__name__}: {str(e)[:80]})"
        pages = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:  # one bad page does not lose the document
                pages.append("")
        return pages, ""
    except Exception as e:
        return [], f"unreadable ({type(e).__name__}: {str(e)[:80]})"


# ---- The index --------------------------------------------------------------------------------------------------------

SCHEMA = f"""
CREATE VIRTUAL TABLE passages USING fts5(
  doc_id UNINDEXED, page UNINDEXED, language UNINDEXED, organisation UNINDEXED, year UNINDEXED, title, text,
  tokenize = '{TOKENIZER}');
CREATE TABLE documents (
  doc_id TEXT PRIMARY KEY, file TEXT, title TEXT, organisation TEXT, org_type TEXT, year INTEGER, language TEXT,
  doc_type TEXT, topics TEXT, url TEXT, landing_page TEXT, licence TEXT, pages INTEGER, status TEXT, reason TEXT,
  passages INTEGER);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""
DOC_COLUMNS = ("doc_id", "file", "title", "organisation", "org_type", "year", "language", "doc_type", "topics", "url",
               "landing_page", "licence", "pages", "status", "reason", "passages")


def _year(v: object) -> int | None:
    try:
        return int(float(str(v)))
    except ValueError:
        return None


def build_index(manifest: Path, files: Path, out: Path, log: Callable[[str], None] = print) -> dict:
    """Build the index of the documents of `manifest` found in `files`, into `out` (written whole, then moved into
    place, so a failed build leaves the old index). Returns its statistics: documents indexed, skipped (with the
    reason), passages, size, seconds."""
    require_fts5()
    started = time.monotonic()
    rows = read_manifest(manifest)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".building")
    tmp.unlink(missing_ok=True)
    skipped: list[tuple[str, str]] = []
    n_passages = 0
    con = sqlite3.connect(tmp)
    try:
        con.executescript(SCHEMA)
        for i, r in enumerate(rows, 1):
            doc_id, name = r["id"].strip(), Path(r["file"]).name
            path = files / name
            year = _year(r.get("year"))
            status, reason, pages = "indexed", "", []
            if not path.exists():
                status, reason = "skipped", "file missing"
            else:
                pages, problem = extract_pages(path)
                if problem:
                    status, reason = "skipped", problem
            texts = [clean_text(p) for p in pages]
            if status == "indexed" and (not pages or sum(len(t) for t in texts) / len(pages) < MIN_CHARS_PER_PAGE):
                status, reason = "skipped", "no text layer (scanned images?)"
            count = 0
            if status == "indexed":
                for no, text in enumerate(texts, 1):
                    if len(text) < MIN_PAGE_CHARS:
                        continue
                    for passage in split_passages(text):
                        con.execute("INSERT INTO passages VALUES (?,?,?,?,?,?,?)",
                                    (doc_id, no, r.get("language", ""), r.get("organisation", ""), year, r.get("title", ""), passage))
                        count += 1
            else:
                skipped.append((doc_id, reason))
                log(f"  skipped {doc_id} ({name}): {reason}")
            n_passages += count
            values = {**{c: r.get(c, "") for c in DOC_COLUMNS}, "doc_id": doc_id, "file": name, "year": year,
                      "pages": len(pages) or _year(r.get("pages")), "status": status, "reason": reason, "passages": count}
            con.execute(f"INSERT INTO documents VALUES ({','.join('?' * len(DOC_COLUMNS))})", [values[c] for c in DOC_COLUMNS])
            if i % 20 == 0:
                log(f"  {i} of {len(rows)} documents read")
        indexed = len(rows) - len(skipped)
        meta = {"schema": SCHEMA_VERSION, "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "manifest_fingerprint": manifest_fingerprint(manifest), "documents": str(indexed),
                "documents_in_manifest": str(len(rows)), "passages": str(n_passages), "tokenizer": TOKENIZER}
        con.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
        con.execute("INSERT INTO passages(passages) VALUES ('optimize')")
        con.commit()
    finally:
        con.close()
    tmp.replace(out)
    return {"documents": indexed, "in_manifest": len(rows), "skipped": skipped, "passages": n_passages,
            "size_mb": out.stat().st_size / 1e6, "seconds": time.monotonic() - started, "index": str(out)}


def connect(path: Path | None = None) -> sqlite3.Connection:
    """A read-only connection to the index; DocumentIndexError when there is none."""
    path = path or index_path()
    if not path.is_file():
        raise DocumentIndexError("The reference document index is not built on this computer.")
    require_fts5()
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    con.create_function("fold", 1, fold, deterministic=True)
    return con


def index_info(path: Path | None = None) -> dict | None:
    """The version of the index, for the provenance of an answer: build date, manifest fingerprint, documents indexed
    and passages. None when there is no readable index."""
    try:
        with contextlib.closing(connect(path)) as con:
            meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    except (DocumentIndexError, sqlite3.Error):
        return None
    return {"built_at": meta.get("built_at"), "manifest_fingerprint": meta.get("manifest_fingerprint"),
            "documents": int(meta.get("documents", 0)), "passages": int(meta.get("passages", 0))}
