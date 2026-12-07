"""fetch_documents.py with a fake opener: no network. It keeps what is there, follows robots.txt, never downloads
from docs.wfp.org, checks what it downloads, and lists the rest for manual download."""
import csv
import hashlib
import io
import urllib.error

import fetch_documents as fd

PDF = b"%PDF-1.4\n" + b"x" * 3000


class FakeOpener:
    """Serves a dict of url -> bytes (or an HTTP status); records every URL asked."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def open(self, request, timeout=None):
        url = request.full_url
        self.asked.append(url)
        assert request.get_header("User-agent") == fd.USER_AGENT
        body = self.pages.get(url, 404)
        if isinstance(body, int):
            raise urllib.error.HTTPError(url, body, "status", {}, None)
        return io.BytesIO(body)


def manifest(tmp_path, rows):
    path = tmp_path / "manifest.csv"
    cols = ["id", "file", "title", "url", "size_kb", "sha256"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})
    return path


def row(i, url, body=PDF, **kw):
    return {"id": f"d{i}", "file": f"d{i}.pdf", "title": f"Document {i}", "url": url, "size_kb": f"{len(body) / 1024:.0f}",
            "sha256": hashlib.sha256(body).hexdigest(), **kw}


def test_downloads_what_robots_allow_and_lists_the_rest(tmp_path):
    rows = [row(1, "https://ok.org/a.pdf"), row(2, "https://ok.org/private/b.pdf"),
            row(3, "https://docs.wfp.org/api/documents/WFP-1/download"), row(4, "https://down.org/c.pdf")]
    opener = FakeOpener({"https://ok.org/robots.txt": b"User-agent: *\nDisallow: /private/\n",
                         "https://ok.org/a.pdf": PDF, "https://ok.org/private/b.pdf": PDF,
                         "https://down.org/robots.txt": 503})
    folder = tmp_path / "docs"
    out = fd.fetch(manifest(tmp_path, rows), folder, opener, log=lambda *_: None)
    assert out["downloaded"] == 1 and (folder / "files" / "d1.pdf").read_bytes() == PDF
    assert {r["id"] for r, _ in out["by_hand"]} == {"d2", "d3", "d4"}
    # Nothing is asked of docs.wfp.org, not even its robots.txt; nothing disallowed is fetched.
    assert not any("wfp.org" in u for u in opener.asked) and "https://ok.org/private/b.pdf" not in opener.asked
    page = (folder / fd.HAND_LIST).read_text(encoding="utf-8")
    assert "https://docs.wfp.org/api/documents/WFP-1/download" in page and "<code>d3.pdf</code>" in page
    assert (folder / "manifest.csv").exists()


def test_keeps_a_file_already_there_and_downloads_nothing(tmp_path):
    folder = tmp_path / "docs"
    (folder / "files").mkdir(parents=True)
    (folder / "files" / "d1.pdf").write_bytes(PDF)
    opener = FakeOpener({})
    out = fd.fetch(manifest(tmp_path, [row(1, "https://ok.org/a.pdf")]), folder, opener, log=lambda *_: None)
    assert out["kept"] == 1 and not opener.asked and not (folder / fd.HAND_LIST).exists()


def test_a_wrong_download_is_dropped(tmp_path):
    good = row(1, "https://ok.org/a.pdf")
    rows = [good, row(2, "https://ok.org/b.pdf"), row(3, "https://ok.org/c.pdf")]
    opener = FakeOpener({"https://ok.org/a.pdf": PDF.replace(b"x", b"y", 1),  # same size, other SHA-256
                         "https://ok.org/b.pdf": b"<html>" + b"x" * 3003,       # not a PDF
                         "https://ok.org/c.pdf": 500})                          # robots.txt 404: no rule
    folder = tmp_path / "docs"
    out = fd.fetch(manifest(tmp_path, rows), folder, opener, log=lambda *_: None)
    assert out["downloaded"] == 0 and len(out["failed"]) == 3
    assert not list((folder / "files").iterdir())  # no partial or wrong file left
    reasons = " ".join(why for _, why in out["failed"])
    assert "SHA-256" in reasons and "not a PDF" in reasons


def test_robots_forbidden_by_status_and_odd_addresses():
    robots = fd.Robots(FakeOpener({"https://locked.org/robots.txt": 403}))
    assert robots.allows("https://locked.org/a.pdf")[0] is False
    assert robots.allows("ftp://x.org/a.pdf")[0] is False
    assert robots.allows("https://DOCUMENTS.wfp.org/a.pdf")[0] is False
    assert robots.allows("") == (False, "no public link recorded: save it by hand")


def test_a_manifest_file_name_cannot_leave_the_files_folder(tmp_path):
    bad = row(1, "https://ok.org/a.pdf", file="../../outside.pdf")
    folder = tmp_path / "docs"
    fd.fetch(manifest(tmp_path, [bad]), folder, FakeOpener({"https://ok.org/a.pdf": PDF}), log=lambda *_: None)
    assert (folder / "files" / "outside.pdf").exists() and not (tmp_path / "outside.pdf").exists()


def test_the_real_manifest_leaves_every_wfp_document_to_the_hand_list():
    rows = fd.read_manifest(fd.MANIFEST)
    robots = fd.Robots(FakeOpener({}))
    wfp = [r for r in rows if "wfp.org/" in r["url"] and r["url"].split("/")[2] in fd.MANUAL_HOSTS]
    assert len(wfp) == 92 and all(robots.allows(r["url"])[0] is False for r in wfp)
