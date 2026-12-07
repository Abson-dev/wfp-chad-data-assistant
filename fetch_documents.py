"""Download the reference documents listed in the manifest into the documents folder, politely.

    python -I fetch_documents.py                       # into WFP_AGENT_DOCS (manifest.csv and files/)
    python -I fetch_documents.py --docs C:\\path\\to\\folder --manifest references/manifest.csv

For each row of the manifest (references/manifest.csv by default, copied into the folder when it has none):
- a file already in files/ with the manifest's SHA-256 is kept, and not downloaded again;
- the site's robots.txt is read first (urllib.robotparser). A URL that it disallows, or whose robots.txt cannot be
  read, is not downloaded. The hosts of MANUAL_HOSTS are never downloaded: docs.wfp.org disallows robots;
- a download must start with %PDF, stay under MAX_BYTES, and have the manifest's size and SHA-256, else it is dropped.

What is left is listed for manual download, with its link and file name, in download_by_hand.html in the folder.
The requests carry a generic User-Agent and nothing about the person who runs them. The PDFs are not to be
redistributed: keep the folder out of any repository.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import os
import shutil
import sys
import urllib.error
import urllib.request
import urllib.robotparser
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parent
MANIFEST = REPO / "references" / "manifest.csv"
USER_AGENT = "Mozilla/5.0 (compatible; reference-document-fetcher/1.0)"
MAX_BYTES = 60 * 1024 * 1024
TIMEOUT = 60
# Hosts never downloaded automatically, whatever their robots.txt says when it is read: docs.wfp.org disallows robots,
# and its documents (also served from documents.wfp.org) are saved by hand.
MANUAL_HOSTS = {"docs.wfp.org", "documents.wfp.org"}
HAND_LIST = "download_by_hand.html"


def read_manifest(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def size_ok(n_bytes: int, size_kb: str) -> bool:
    """The manifest gives the size in kB, rounded: within 1 kB."""
    try:
        return abs(n_bytes / 1024 - float(size_kb)) <= 1.0
    except (TypeError, ValueError):
        return True  # no size in the manifest: the SHA-256 decides


class Robots:
    """robots.txt of each host, read once with the same opener as the downloads."""

    def __init__(self, opener):
        self.opener, self.parsers = opener, {}

    def allows(self, url: str) -> tuple[bool, str]:
        if not (url or "").strip():
            return False, "no public link recorded: save it by hand"
        parts = urlsplit(url)
        host = parts.netloc.lower()
        if parts.scheme not in ("http", "https") or not host:
            return False, "not an http(s) address"
        if host in MANUAL_HOSTS:
            return False, f"{host} disallows robots (robots.txt): save it by hand"
        if host not in self.parsers:
            self.parsers[host] = self._read(f"{parts.scheme}://{parts.netloc}/robots.txt")
        rp = self.parsers[host]
        if rp is None:
            return False, f"robots.txt of {host} could not be read"
        if not rp.can_fetch(USER_AGENT, url):
            return False, f"robots.txt of {host} disallows it"
        return True, ""

    def _read(self, robots_url: str) -> urllib.robotparser.RobotFileParser | None:
        rp = urllib.robotparser.RobotFileParser(robots_url)
        try:
            with self.opener.open(_request(robots_url), timeout=TIMEOUT) as r:
                rp.parse(r.read().decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                rp.disallow_all = True  # as urllib.robotparser reads it
            elif 400 <= e.code < 500:
                rp.allow_all = True  # no robots.txt: no rule
            else:
                return None
        except (urllib.error.URLError, OSError, ValueError):
            return None
        return rp


def _request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*"})


def download(opener, url: str, target: Path, row: dict) -> str:
    """Download url into target; '' on success, else why it was dropped (nothing is left behind)."""
    part = target.with_name(target.name + ".part")
    try:
        with opener.open(_request(url), timeout=TIMEOUT) as r, open(part, "wb") as f:
            total, first = 0, b""
            while block := r.read(1 << 16):
                if not first:
                    first = block[:5]
                total += len(block)
                if total > MAX_BYTES:
                    raise ValueError(f"larger than {MAX_BYTES // (1024 * 1024)} MB")
                f.write(block)
        if not first.startswith(b"%PDF"):
            raise ValueError("not a PDF")
        if not size_ok(total, row.get("size_kb", "")):
            raise ValueError(f"size {total / 1024:.0f} kB, the manifest says {row.get('size_kb')} kB")
        want = (row.get("sha256") or "").strip().lower()
        if want and sha256_of(part) != want:
            raise ValueError("SHA-256 differs from the manifest")
        part.replace(target)
        return ""
    except (urllib.error.URLError, OSError, ValueError) as e:
        part.unlink(missing_ok=True)
        return str(getattr(e, "reason", None) or e)


def fetch(manifest: Path, folder: Path, opener=None, log=print) -> dict:
    """Bring the folder up to date with the manifest. Returns {kept, downloaded, by_hand: [(row, why)], failed: [(row, why)]}."""
    opener = opener or urllib.request.build_opener()
    files = folder / "files"
    files.mkdir(parents=True, exist_ok=True)
    if not (folder / "manifest.csv").exists():
        shutil.copyfile(manifest, folder / "manifest.csv")
    robots = Robots(opener)
    out = {"kept": 0, "downloaded": 0, "by_hand": [], "failed": []}
    for row in read_manifest(manifest):
        name = Path(row["file"]).name  # never a path out of files/
        target = files / name
        want = (row.get("sha256") or "").strip().lower()
        if target.exists() and (not want or sha256_of(target) == want):
            out["kept"] += 1
            continue
        allowed, why = robots.allows(row.get("url", ""))
        if not allowed:
            out["by_hand"].append((row, why))
            continue
        problem = download(opener, row["url"], target, row)
        if problem:
            out["failed"].append((row, problem))
            log(f"  {row['id']}: not downloaded ({problem})")
        else:
            out["downloaded"] += 1
            log(f"  {row['id']}: downloaded")
    write_hand_list(folder / HAND_LIST, out["by_hand"] + out["failed"])
    return out


def write_hand_list(path: Path, rows: list[tuple[dict, str]]) -> None:
    """The documents to save by hand: link, file name to save under, and why."""
    if not rows:
        path.unlink(missing_ok=True)
        return
    lines = ['<!doctype html><meta charset="utf-8"><title>Reference documents to download by hand</title>',
             "<style>body{font-family:Segoe UI,sans-serif;margin:24px}td{padding:4px 8px;border-bottom:1px solid #ddd}</style>",
             "<h1>Reference documents to download by hand</h1>",
             "<p>These documents were not downloaded automatically. Open each link in your browser and save the PDF under "
             "the name given, in the <code>files/</code> folder next to this page. Do not redistribute them.</p>",
             "<table><tr><th>id</th><th>Title</th><th>Save as</th><th>Why</th></tr>"]
    for row, why in rows:
        e = html.escape
        lines.append(f'<tr><td>{e(row["id"])}</td><td><a href="{e(row.get("url", ""))}">{e(row.get("title", ""))}</a></td>'
                     f"<td><code>{e(Path(row['file']).name)}</code></td><td>{e(why)}</td></tr>")
    lines.append("</table>")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--docs", type=Path, default=os.environ.get("WFP_AGENT_DOCS"), help="documents folder (WFP_AGENT_DOCS)")
    p.add_argument("--manifest", type=Path, default=MANIFEST, help="the manifest to follow")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not a.docs:
        p.error("set WFP_AGENT_DOCS, or give --docs: the folder that holds (or will hold) manifest.csv and files/")
    if os.environ.get("WFP_AGENT_SYSTEM_CERTS", "true").lower() != "false":
        try:  # networks that inspect HTTPS: trust the system's certificates, still verified
            import truststore

            truststore.inject_into_ssl()
        except ImportError:
            pass
    out = fetch(a.manifest, Path(a.docs))
    print(f"{out['kept']} already there, {out['downloaded']} downloaded, {len(out['by_hand'])} to download by hand, "
          f"{len(out['failed'])} failed.")
    if out["by_hand"] or out["failed"]:
        print(f"Save the others by hand: open {Path(a.docs) / HAND_LIST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
