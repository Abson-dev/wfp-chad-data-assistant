"""Scan the metadata of a new survey round for the agent's suggest_mapping tool. No data row is read.

Needs pyreadstat (pip install pyreadstat), which the agent itself does not need:
  python scan_round.py "path/to/new_round.sav" R11
  python scan_round.py "path/to/new_round.dta" R11
  python scan_round.py "path/to/invented.sav" R11 --demo     # an invented file, into the demo tables

Writes <WFP_AGENT_DATA>/new_rounds/<round_id>.csv: each column's name, question label and type, and how many value
labels it has. The value labels themselves are left out, because they can name villages or enumerators.

The file is WFP's: scanning a real round needs the valid data-sharing agreement (agreement.local.json), as the build
does. Run it on the computer that holds the file, and never put the file in this repository.
"""
from __future__ import annotations

import csv
import os
import re
import sys
from pathlib import Path

from wfp_agent import agreement

AGENT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("WFP_AGENT_DATA", AGENT / "data"))
ROUND_ID = re.compile(r"R\d{2}")


def clean(label: str) -> str:
    """A question label on one line, without HTML tags (some survey tools put them in the labels)."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", label or "")).strip()


def scan(path: Path) -> list[dict]:
    """Name, label, type and number of value labels of each column of an SPSS or Stata file, read without its rows."""
    import pyreadstat

    reader = {".sav": pyreadstat.read_sav, ".zsav": pyreadstat.read_sav, ".dta": pyreadstat.read_dta}.get(path.suffix.lower())
    if reader is None:
        sys.exit(f"{path.name}: give an SPSS (.sav) or Stata (.dta) file.")
    _, meta = reader(str(path), metadataonly=True)
    codes = meta.variable_value_labels or {}
    return [{"variable": name, "label": clean(meta.column_names_to_labels.get(name) or ""),
             "type": meta.readstat_variable_types.get(name, ""), "n_codes": len(codes.get(name, {}))}
            for name in meta.column_names]


def write(rows: list[dict], round_id: str, data: Path = DATA) -> Path:
    out = data / "new_rounds"
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{round_id}.csv"
    with open(target, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["variable", "label", "type", "n_codes"])
        w.writeheader()
        w.writerows(rows)
    return target


def main(argv: list[str]) -> None:
    demo = "--demo" in argv
    argv = [a for a in argv if a != "--demo"]
    if len(argv) != 2:
        sys.exit(__doc__)
    path, round_id = Path(argv[0]), argv[1].strip().upper()
    if not ROUND_ID.fullmatch(round_id):
        sys.exit("The round id must look like R11.")
    if not path.is_file():
        sys.exit(f"No file at {path}.")
    # Demo tables take only an invented file, said so with --demo; a real file goes with the real tables and the agreement.
    if agreement.is_synthetic(DATA) and not demo:
        sys.exit(f"{DATA} holds the invented demo tables. Scan an invented file there with --demo, or a real round "
                 "with WFP_AGENT_DATA set to the real tables.")
    if demo and not agreement.is_synthetic(DATA):
        sys.exit("--demo writes to the demo tables only: set WFP_AGENT_DATA=demo_data.")
    try:
        agreement.require(DATA)
    except agreement.AgreementError as exc:
        sys.exit(str(exc))
    target = write(scan(path), round_id)
    print(f"Columns of {path.name} written to {target} (names, labels and types only).")
    print(f"Then ask the assistant, or: python wfp_cli.py suggest_mapping new_round={round_id} family=<family>")


if __name__ == "__main__":
    main(sys.argv[1:])
