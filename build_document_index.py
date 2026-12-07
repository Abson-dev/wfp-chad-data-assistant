"""Build the search index of the reference documents (SQLite FTS5) from their PDFs. Run it by hand with -I: the
documents are untrusted files.

    python -I build_document_index.py                      # WFP_AGENT_DOCS -> WFP_AGENT_DOCS_INDEX (or the state folder)
    python -I build_document_index.py --docs C:\\path\\to\\folder --index C:\\path\\to\\document_index.sqlite

The documents folder holds manifest.csv and files/ (fetch_documents.py). The index is rebuilt whole each time, so
running it again gives the same index; it never goes into the repository. See wfp_agent/documents.py.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from wfp_agent import documents  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--docs", type=Path, default=os.environ.get("WFP_AGENT_DOCS"), help="documents folder (WFP_AGENT_DOCS)")
    p.add_argument("--manifest", type=Path, help="default: manifest.csv in the documents folder, else references/manifest.csv")
    p.add_argument("--index", type=Path, default=None, help="index file (default: WFP_AGENT_DOCS_INDEX, else the state folder)")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not a.docs:
        p.error("set WFP_AGENT_DOCS, or give --docs: the folder that holds manifest.csv and files/")
    docs = Path(a.docs)
    manifest = a.manifest or (docs / "manifest.csv" if (docs / "manifest.csv").exists() else documents.MANIFEST)
    index = a.index or documents.index_path()
    if not (docs / "files").is_dir():
        p.error(f"no files/ folder in {docs}: get the PDFs first (python -I fetch_documents.py)")
    try:
        documents.require_fts5()
    except documents.DocumentIndexError as e:
        print(e)
        return 2
    print(f"Indexing the documents of {manifest} found in {docs / 'files'} ...")
    s = documents.build_index(manifest, docs / "files", index)
    print(f"\n{s['documents']} of {s['in_manifest']} documents indexed, {s['passages']:,} passages, {s['size_mb']:.1f} MB, "
          f"{s['seconds']:.0f} s.\nIndex: {s['index']}")
    if s["skipped"]:
        print(f"{len(s['skipped'])} skipped:")
        for doc_id, why in s["skipped"]:
            print(f"  {doc_id}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
