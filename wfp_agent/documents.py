"""The reference documents: a local library of public reports (WFP, FEWS NET, the Cadre Harmonisé, the World Bank,
IFPRI, OCHA...) on the context, indicators and methods of the surveys, searchable and readable by the assistant. It
holds WFP's own documents on the programme too (the Chad resilience evaluation, the country plans and their
evaluations, the Sahel programme's notes, the resilience policy): one library, one search, one way to cite.

The PDFs are not in this repository: references/manifest.csv lists them with their source and licence,
fetch_documents.py downloads those whose site allows it, and build_document_index.py extracts their text into a
SQLite FTS5 index on this computer (build_index below, the only part that needs pypdf). Where things are:
- WFP_AGENT_DOCS: the documents folder, holding manifest.csv and files/ (the PDFs);
- WFP_AGENT_DOCS_INDEX: the index file; by default document_index.sqlite in the state folder (WFP_AGENT_STATE, else
  %LOCALAPPDATA%\\wfp-chad-data-assistant, else local/), out of the repository and out of OneDrive.

The index has one row per passage (about 1,200 characters, within one page, with a small overlap): document id, page,
language, organisation, year, title and text, tokenised with unicode61 remove_diacritics 2, so that case and accents
do not matter. It also keeps the whole text of each page, to read pages (read_pages). It records its build date, a
fingerprint of the manifest and the documents indexed or skipped.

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
SCHEMA_VERSION = "2"  # 2: the text of each page (read_pages)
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
        # pypdf opens an encrypted file with the empty password at once: AES needs the cryptography package.
        kind = "encrypted" if "crypt" in f"{type(e).__name__} {e}".lower() or "AES" in str(e) else "unreadable"
        return [], f"{kind} ({type(e).__name__}: {str(e)[:80]})"


# ---- The index --------------------------------------------------------------------------------------------------------

SCHEMA = f"""
CREATE VIRTUAL TABLE passages USING fts5(
  doc_id UNINDEXED, page UNINDEXED, language UNINDEXED, organisation UNINDEXED, year UNINDEXED, title, text,
  tokenize = '{TOKENIZER}');
CREATE TABLE documents (
  doc_id TEXT PRIMARY KEY, file TEXT, title TEXT, organisation TEXT, org_type TEXT, year INTEGER, language TEXT,
  doc_type TEXT, topics TEXT, url TEXT, landing_page TEXT, licence TEXT, pages INTEGER, status TEXT, reason TEXT,
  passages INTEGER);
CREATE TABLE pages (doc_id TEXT, page INTEGER, text TEXT, PRIMARY KEY (doc_id, page));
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
                    con.execute("INSERT INTO pages VALUES (?,?,?)", (doc_id, no, text))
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
    con.create_function("words", 1, words, deterministic=True)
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


# ---- Search -----------------------------------------------------------------------------------------------------------

SYNONYMS = REFERENCES / "synonyms.csv"
# Words that say nothing about the subject, in English and French (after folding: no accents).
_STOP = """
a about above after again all also an and any are as at be been before being between both but by can could did do
does doing during each few for from had has have having how i if in into is it its itself just more most no nor not
now of off on once only or other our out over own same should so some such than that the their them then there these
they this those through to too under until up very was we were what when where which while who whom why will with
would you your give show tell find explain according document documents report reports say says said au aux avec ce
ces cet cette comme dans de des du elle elles en est et etre eux il ils je la le les leur leurs lui ma mais me meme
mes moi mon ne nos notre nous on ou par pas pour qu que quel quelle quelles quels qui sa sans se ses son sont sur ta
te tes toi ton tu un une vos votre vous selon quoi comment donne donner dit dire
"""
STOPWORDS = set(_STOP.split())
LANGUAGES = {"en": "en", "english": "en", "anglais": "en", "fr": "fr", "french": "fr", "francais": "fr"}
MAX_PER_DOCUMENT = 2
EXCERPT = 800


def tokens(s: object) -> list[str]:
    """Words as the index reads them: folded, split on anything that is not a letter or a digit."""
    return re.findall(r"[a-z0-9]+", fold(s))


def words(s: object) -> str:
    """The words of a text between spaces, so that ' wfp ' is found as a word: ' world food programme wfp vam '."""
    return " " + " ".join(tokens(s)) + " "


def _read_synonyms(path: Path) -> dict[str, list[list[list[str]]]]:
    out: dict[str, list[list[list[str]]]] = {"term": [], "organisation": []}
    if not path.is_file():
        return out
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            alts = list(dict.fromkeys(tuple(tokens(t)) for t in (row.get("terms") or "").split("|")))
            alts = [list(a) for a in alts if a]
            if len(alts) > 1 and row.get("kind") in out:
                out[row["kind"]].append(alts)
    return out


_SYNONYMS: dict[tuple[str, float], dict] = {}


def synonyms(path: Path | None = None) -> dict[str, list[list[list[str]]]]:
    """The groups of equivalent terms (English and French) of references/synonyms.csv, read again when it changes."""
    path = path or SYNONYMS
    key = (str(path), path.stat().st_mtime if path.is_file() else 0.0)
    if key not in _SYNONYMS:
        _SYNONYMS.clear()
        _SYNONYMS[key] = _read_synonyms(path)
    return _SYNONYMS[key]


def query_groups(query: str) -> list[list[list[str]]]:
    """The query as groups of alternatives: a term of the synonym list found in the query brings all its equivalents
    (each a word or a phrase); every other word (not a stop word) is a group of its own. Only letters and digits
    survive, so nothing of the query reaches FTS5 as syntax."""
    ws = tokens(query)
    used = [False] * len(ws)
    found: list[tuple[int, list[list[str]]]] = []
    for group in synonyms()["term"]:
        for alt in sorted(group, key=len, reverse=True):
            n = len(alt)
            hit = next((i for i in range(len(ws) - n + 1) if ws[i:i + n] == alt and not any(used[i:i + n])), None)
            if hit is not None:
                used[hit:hit + n] = [True] * n
                found.append((hit, group))
                break
    for i, w in enumerate(ws):
        if not used[i] and w not in STOPWORDS and (len(w) >= 2 or w.isdigit()):
            used[i] = True
            found.append((i, [[w]]))
    groups, seen = [], set()
    for _, g in sorted(found, key=lambda x: x[0]):
        key = tuple(tuple(a) for a in g)
        if key not in seen:
            seen.add(key)
            groups.append(g)
    return groups


def _alternative(alt: list[str]) -> str:
    if len(alt) > 1:
        return '"' + " ".join(alt) + '"'
    w = alt[0]
    return f'"{w}"*' if len(w) >= 4 and w.isalpha() else f'"{w}"'  # a word also finds its plural and longer forms


def fts_query(groups: list[list[list[str]]], mode: str = "AND") -> str:
    return f" {mode} ".join("(" + " OR ".join(_alternative(a) for a in g) + ")" for g in groups)


def organisation_aliases(name: str) -> list[str]:
    """The names an organisation filter matches, as words: the name, and its equivalents (WFP and PAM, World Bank and
    Banque mondiale...)."""
    want = " ".join(tokens(name))
    out = [want]
    for group in synonyms()["organisation"]:
        names = [" ".join(a) for a in group]
        if any(f" {n} " in f" {want} " or f" {want} " in f" {n} " for n in names):
            out += names
    return list(dict.fromkeys(x for x in out if x))


def _fold_same_length(s: str) -> str:
    out = "".join((fold(c)[:1] or c.lower()) for c in s)
    return out if len(out) == len(s) else s.lower()


def excerpt(text: str, terms: list[str], width: int = EXCERPT) -> str:
    """At most `width` characters of a passage, starting a little before the first word of the query found in it."""
    if len(text) <= width:
        return text
    low = _fold_same_length(text)
    hits = [m.start() for w in terms if len(w) >= 3 for m in [re.search(rf"\b{re.escape(w)}", low)] if m]
    start = max(0, min(hits) - 200) if hits else 0
    if start:
        space = text.find(" ", start)
        start = space + 1 if 0 <= space < start + 40 else start
    start = min(start, max(0, len(text) - width))
    cut = text[start:start + width]
    if start + width < len(text):
        space = cut.rfind(" ")
        cut = cut[:space] if space > width - 80 else cut
    return ("..." if start else "") + cut + ("..." if start + len(cut) < len(text) else "")


def _language(language: str | None) -> str | None:
    if not (language and language.strip()):
        return None
    lang = LANGUAGES.get(fold(language).strip())
    if lang is None:
        raise ValueError("language must be en or fr.")
    return lang


def find_documents(con: sqlite3.Connection, document: str) -> list[dict]:
    """The documents that `document` names: its id (e.g. wfp-022), or words that its title, file name or links all
    contain (a WFP number such as WFP-0000155096 is found in the links). Case and accents do not matter."""
    rows = [dict(r) for r in con.execute(
        "SELECT doc_id, file, title, organisation, year, language, pages, url, landing_page, licence, status "
        "FROM documents ORDER BY doc_id")]
    want = fold(document).strip()
    exact = [r for r in rows if fold(r["doc_id"]) == want]
    if exact or not tokens(want):
        return exact
    terms = [t for t in tokens(want) if t not in STOPWORDS] or tokens(want)
    # A word of the title or the file name, or its longer forms ("eval" finds "evaluation").
    return [r for r in rows if all(f" {t}" in words(f"{r['title']} {r['file']} {r['url']} {r['landing_page']}") for t in terms)]


def search(query: str, language: str | None = None, organisation: str | None = None, year_from: int | None = None,
           year_to: int | None = None, limit: int = 5, document: str | None = None, path: Path | None = None) -> dict:
    """The passages that best match the query (BM25), at most MAX_PER_DOCUMENT per document (or all `limit` from one
    document when `document` names it, one per page): first those with every group of the query, then, if fewer than `limit`,
    those with any. Returns {hits, groups}. Raises DocumentIndexError without an index, ValueError on a bad argument
    (and when `document` names no document)."""
    groups = query_groups(query)
    if not groups:
        raise ValueError("The query has no word to search: give the words of the subject, e.g. \"food consumption score thresholds\".")
    lang = _language(language)
    limit = max(1, min(int(limit or 5), 10))
    where, params = [], []
    per_document = MAX_PER_DOCUMENT
    if document and document.strip():
        with contextlib.closing(connect(path)) as con:
            named = find_documents(con, document)
        if not named:
            raise ValueError(f"No reference document matches '{document}': give its id (e.g. wfp-022) or words of its "
                             "title; list_documents gives the catalogue.")
        where.append(f"doc_id IN ({','.join('?' * len(named))})")
        params += [r["doc_id"] for r in named]
        per_document = limit
    if lang:
        where.append("language = ?")
        params.append(lang)
    if organisation and organisation.strip():
        names = organisation_aliases(organisation)
        where.append("(" + " OR ".join("words(organisation) LIKE ?" for _ in names) + ")")
        params += [f"% {n} %" for n in names]
    for value, op in ((year_from, ">="), (year_to, "<=")):
        if value not in (None, ""):
            where.append(f"year {op} ?")
            params.append(int(value))
    filters = "".join(f" AND {w}" for w in where)
    sql = ("SELECT doc_id, page, language, organisation, year, title, text, bm25(passages, 0, 0, 0, 0, 0, 0.5, 1.0) AS score "
           f"FROM passages WHERE passages MATCH ?{filters} ORDER BY score LIMIT ?")
    hits: list[dict] = []
    per_doc: dict[str, int] = {}
    seen: set[tuple] = set()
    modes = []
    with contextlib.closing(connect(path)) as con:
        for m in ("AND", "OR") if len(groups) > 1 else ("AND",):
            if len(hits) >= limit:
                break
            modes.append(m)
            for r in con.execute(sql, [fts_query(groups, m), *params, limit * 8]):
                # In one document, one passage per page: the page is then read whole with read_pages.
                key = (r["doc_id"], r["page"]) if per_document > MAX_PER_DOCUMENT else (r["doc_id"], r["page"], r["text"][:80])
                if key in seen or per_doc.get(r["doc_id"], 0) >= per_document:
                    continue
                seen.add(key)
                per_doc[r["doc_id"]] = per_doc.get(r["doc_id"], 0) + 1
                hits.append({**dict(r), "match": "every word" if m == "AND" else "some words"})
                if len(hits) >= limit:
                    break
        meta = {}
        if hits:
            ids = sorted({h["doc_id"] for h in hits})
            q = f"SELECT doc_id, url, licence, doc_type FROM documents WHERE doc_id IN ({','.join('?' * len(ids))})"
            meta = {r["doc_id"]: dict(r) for r in con.execute(q, ids)}
    terms = [w for g in groups for a in g for w in a]
    for h in hits:
        h.update({k: meta.get(h["doc_id"], {}).get(k) or "" for k in ("url", "licence", "doc_type")})
        h["passage"] = excerpt(h.pop("text"), terms)
        h["score"] = round(-float(h["score"]), 3)
    return {"hits": hits, "groups": len(groups)}


def catalogue(topic: str | None = None, organisation: str | None = None, language: str | None = None,
              path: Path | None = None) -> list[dict]:
    """The rows of the library (no text): id, title, organisation, year, language, type, topics, pages, url, licence,
    and whether the document is indexed. Filters: a topic (in the topics, type or title), an organisation (with its
    equivalents) and a language."""
    lang = _language(language)
    with contextlib.closing(connect(path)) as con:
        rows = [dict(r) for r in con.execute(
            "SELECT doc_id, title, organisation, year, language, doc_type, topics, pages, url, licence, status, reason "
            "FROM documents ORDER BY doc_id")]
    if topic and topic.strip():
        want = words(topic)
        rows = [r for r in rows if want in words(f"{r['topics']} {r['doc_type']} {r['title']}")]
    if organisation and organisation.strip():
        names = organisation_aliases(organisation)
        rows = [r for r in rows if any(f" {n} " in words(r["organisation"]) for n in names)]
    if lang:
        rows = [r for r in rows if r["language"] == lang]
    return rows


def read_pages(document: str, pages: list[int] | None = None, most: int = 6, path: Path | None = None) -> dict:
    """The text of pages of one document of the library: those asked (at most `most`), or its first `most` pages.
    Returns {document, pages (the numbers read), text: [(page, text)], empty (pages asked without text: images or
    blank), more (pages asked beyond `most`)} or, when several documents match, {choices}. Raises ValueError when no
    document matches or it is not indexed, DocumentIndexError without an index or with an index built before pages
    were kept (schema 1)."""
    with contextlib.closing(connect(path)) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pages'").fetchone():
            raise DocumentIndexError("The reference document index was built by an older version, which did not keep the "
                                     "pages: rebuild it with python -I build_document_index.py.")
        named = find_documents(con, document)
        if not named:
            raise ValueError(f"No reference document matches '{document}': give its id (e.g. wfp-022) or words of its "
                             "title; list_documents gives the catalogue.")
        if len(named) > 1:
            return {"choices": named}
        doc = named[0]
        if doc["status"] != "indexed":
            raise ValueError(f"{doc['doc_id']} ({doc['title']}) is in the catalogue but not indexed on this computer, so it "
                             "cannot be read.")
        last = int(doc["pages"] or 0)
        wanted = [n for n in dict.fromkeys(pages or range(1, last + 1)) if 1 <= n <= last]
        more = len(wanted) > most
        wanted = wanted[:most]
        text = [(r["page"], r["text"]) for r in con.execute(
            f"SELECT page, text FROM pages WHERE doc_id = ? AND page IN ({','.join('?' * len(wanted))}) ORDER BY page",
            [doc["doc_id"], *wanted])] if wanted else []
    found = {p for p, _ in text}
    return {"document": doc, "pages": wanted, "text": text, "empty": [n for n in wanted if n not in found], "more": more}


# ---- The documents an answer cites ------------------------------------------------------------------------------------

PAGE = re.compile(r"\b(?:pp?|pages?)\.?\s*(\d+)(?:\s*[-\u2013]\s*(\d+))?", re.IGNORECASE)


def short_title(title: str) -> str:
    """The title up to its first separator (comma, colon, parenthesis, dash) after at least 20 characters."""
    for m in re.finditer(r"\s*(?:[,:;(\[]| - )", title or ""):
        if m.start() >= 20:
            return title[:m.start()]
    return title or ""


def organisation_names(organisation: str) -> list[str]:
    """The names an answer may give an organisation, as words: its acronyms in parentheses, its first name, and their
    equivalents (WFP and PAM...)."""
    names = [x for x in re.findall(r"\(([^)]+)\)", organisation or "")]
    names.append(re.split(r"\s*(?:\(|,| and | et )", organisation or "")[0])
    out = [" ".join(tokens(n)) for n in names]
    for n in list(out):
        out += organisation_aliases(n)
    return [x for x in dict.fromkeys(out) if x]


def pages_said(answer: str) -> set[int]:
    """The page numbers an answer cites: "p. 12", "pp. 12-14", "page 3"."""
    out: set[int] = set()
    for m in PAGE.finditer(answer or ""):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        out.update(range(a, min(b, a + 50) + 1))
    return out


def cited(answer: str, hits: list[dict]) -> list[dict]:
    """The reference documents an answer cites, among the passages the tools returned in this question: a document is
    cited when the answer names its id or its short title, or names its organisation and year with a page of a passage
    returned. Each with its title, organisation, year, the returned pages the answer cites, url and licence."""
    text, said = words(answer), pages_said(answer)
    years = set(tokens(answer))
    by_doc: dict[str, list[dict]] = {}
    for h in hits:
        by_doc.setdefault(h["doc_id"], []).append(h)
    out = []
    for doc_id, hs in by_doc.items():
        h = hs[0]
        title = words(short_title(h.get("title", "")))
        pages = sorted({int(x["page"]) for x in hs} & said)
        named = words(doc_id) in text or (len(title.split()) >= 2 and title in text)
        by_org = str(h.get("year")) in years and any(f" {n} " in text for n in organisation_names(h.get("organisation", "")))
        if named or (by_org and pages):
            out.append({"doc_id": doc_id, "title": h.get("title", ""), "organisation": h.get("organisation", ""),
                        "year": h.get("year"), "pages": pages, "url": h.get("url", ""), "licence": h.get("licence", "")})
    return out
