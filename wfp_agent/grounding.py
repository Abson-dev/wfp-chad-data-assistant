"""Check that every figure in an answer comes from the tool results.

The design follows IFPRI's RIAPA-AI (Discussion Paper 2424, 2026): the model's narrative must rest only on numbers the
deterministic engine produced. Here the engine is the dashboard's aggregate tables, and this module checks the
answer after the model has written it. It extracts every number the answer states and looks for it, at the
precision the answer gives, among the numbers of this question's tool outputs. Only these are sources.

The question, the earlier turns of the conversation and the instructions are not sources: a number the user wrote,
or one repeated from an earlier answer (whose tool results are not kept), was not produced by the tools of this
question. A number found only there is reported apart ("found only in the question, an earlier answer or the
instructions"); a number found nowhere is unverified. It is a warning, not a proof: a number can be found by
chance, and the check cannot tell whether a found number is used in the right place.

How a number is read:
- "45.9pp", "2.5M", "2.5 M", "1.2bn", "3k": the number ends where the letters start; M, bn, k, million, billion,
  milliard scale it.
- A group of thousands starts with 1 to 3 digits: "1 234", "12 345 678" and "1,234" are one number each, but
  "En 2022 312 décès" is 2022 and 312.
- "12,000" or "4.000" is read as thousands. Its decimal reading (12.0, 4.0) is accepted only when a source writes
  that number with the same number of decimals. Sources are read the same way: a grouped number in prose is one
  number, never its groups; cells of a CSV table are read one by one.
- A written negative ("-3.2", "−3.2", not the hyphen of a range or a date) must match a negative source value, and
  a written "+" a positive one. A number written without a sign may match by absolute value, because "a fall of 3.2
  points" is a normal way to write -3.2; words such as rise or fall are not checked.
- Tolerance: rounded to what is written (an integer within 0.5, one decimal within 0.05...).
- A percentage ("45 %", "45 percent") is compared only with values that can be percentages: values written with a
  "%" or with decimals, values of a column whose name says it is a share (pct, percent, share, rate), and fractions
  from 0 to 1 times 100. It is not compared with whole-number counts.

Skipped (counted and shown as not checked): whole numbers from 0 to 12 (ranks, months, small counts) and years
(4 digits without separator, 1990 to 2035), unless followed by "%" or a count noun (households, ménages, deaths,
décès, cases, cas, people, personnes, children, enfants, women, femmes); dates; and numbers that are part of a name
(R10, v9, LhCSIStress1, q09).
"""
from __future__ import annotations

import bisect
import csv
import io
import re

DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T[\d:.]+Z?)?\b")
SPACES = r" \u00a0\u202f\u2009"  # for a regex class: space, no-break, narrow no-break and thin spaces
NUMBER = re.compile(
    r"(?<![\w.,])"
    r"(?P<int>(?P<cgroup>[1-9]\d{0,2}(?:,\d{3})+)(?!\d)"
    rf"|(?P<sgroup>[1-9]\d{{0,2}}(?:[{SPACES}]\d{{3}})+)(?!\d)"
    r"|(?P<dgroup>[1-9]\d{0,2}(?:\.\d{3}){2,})(?!\d)"
    r"|\d+)"
    r"(?:(?P<sep>[.,])(?P<dec>\d+))?"
    r"(?:[ \u00a0]?(?P<scale>milliards?|billions?|bn|millions?|mn|M|k)(?![A-Za-z\u00c0-\u00ff]))?"
)
COUNT_NOUN = re.compile(
    r"\s*(?:%|percent\b|per cent\b|pour cent\b|(?:décès|deaths?|cas|cases?|ménages?|households?|personnes?|people|persons?"
    r"|enfants?|children|child|femmes?|women|woman)\b)", re.IGNORECASE)
PERCENT = re.compile(r"\s*(?:%|percent\b|per cent\b|pour cent\b)", re.IGNORECASE)
# A header line of a table the tools return as CSV: column names only.
CSV_HEADER = re.compile(r"^\ufeff?[A-Za-z_][^,]*(?:,[A-Za-z_][^,]*)+$")
PCT_COLUMN = re.compile(r"pct|percent|share|rate|%", re.IGNORECASE)
SCALES = {"milliard": 1e9, "milliards": 1e9, "billion": 1e9, "billions": 1e9, "bn": 1e9,
          "million": 1e6, "millions": 1e6, "mn": 1e6, "M": 1e6, "k": 1e3}
GROUPED = re.compile(rf"(?<![\d.,])[1-9]\d{{0,2}}(?:[{SPACES}]\d{{3}})+(?!\d)")


def join_thousands(text: str) -> str:
    """Remove the spaces inside groups of thousands ("17 255" -> "17255"), leaving "2022 312" as it is."""
    return GROUPED.sub(lambda m: re.sub(f"[{SPACES}]", "", m.group(0)), text or "")


class _Number:
    """One number as written: its readings (value, tolerance, decimals a source must write it with or None), its sign,
    whether it is a percentage, and whether it is skipped (a small whole number or a year)."""

    def __init__(self, m: re.Match, text: str):
        self.written = m.group(0).strip()
        whole, sep, dec, scale_word = m["int"], m["sep"], m["dec"], m["scale"]
        scale = SCALES.get(scale_word or "", 1.0)
        after = text[m.end():m.end() + 30]
        self.percent = bool(PERCENT.match(after))
        self.sign = _sign(text, m.start())
        grouped = bool(m["cgroup"] or m["sgroup"] or m["dgroup"])
        digits = re.sub(rf"[,.{SPACES}]", "", whole)
        self.decimals = len(dec) if sep else 0
        # The value as literally written with its decimals, e.g. 12.000 for "12.000" (no scale).
        self.literal = (round(float(f"{digits}.{dec}"), len(dec)), len(dec)) if sep and not scale_word else None
        readings: list[tuple[float, float, int | None]] = []
        if not sep:
            readings.append((float(digits), 0.5, None))
            if m["cgroup"] and whole.count(",") == 1:  # "12,000": thousands, or a decimal comma written by a source
                a, b = whole.split(",")
                readings.append((float(f"{a}.{b}"), 0.5 * 10 ** -len(b), len(b)))
        elif grouped:  # "1,234.5" or "12 345,5": grouped thousands, then decimals
            readings.append((float(f"{digits}.{dec}"), 0.5 * 10 ** -len(dec), None))
        elif len(dec) == 3 and whole[0] != "0" and len(whole) <= 3:
            # "4.000" or "17,255": thousands first; the decimal reading only if a source writes it so.
            readings.append((float(whole + dec), 0.5, None))
            readings.append((float(f"{whole}.{dec}"), 0.0005, 3))
        else:
            readings.append((float(f"{whole}.{dec}"), 0.5 * 10 ** -len(dec), None))
        self.readings = [(v * scale, tol * scale, need) for v, tol, need in readings]
        plain_whole = not sep and not scale_word
        counted = bool(COUNT_NOUN.match(after))
        value = self.readings[0][0]
        small = plain_whole and not grouped and 0 <= value <= 12
        year = plain_whole and not grouped and len(whole) == 4 and 1990 <= value <= 2035
        self.skipped = (small or year) and not counted


def _sign(text: str, start: int) -> str:
    """'-' or '+' when the number is written with a sign, '' otherwise. A hyphen after a digit or a letter belongs to a
    range or a name ("2019-2023", "R-10"), not to the number."""
    if start == 0 or text[start - 1] not in "-−+":
        return ""
    before = text[start - 2] if start >= 2 else " "
    if before.isalnum() or before in ".,%":
        return ""
    return "+" if text[start - 1] == "+" else "-"


def _numbers(text: str) -> list[_Number]:
    text = DATE.sub(" ", text or "")
    return [_Number(m, text) for m in NUMBER.finditer(text)]


def _pieces(text: str) -> list[tuple[str, bool]]:
    """Split a tool output into prose and table cells: (text, is a share). The rows under a CSV header are read cell by
    cell (a cell with a comma is quoted, so it stays whole); everything else is prose."""
    out: list[tuple[str, bool]] = []
    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        if not CSV_HEADER.match(lines[i]):
            out.append((lines[i], False))
            i += 1
            continue
        header = next(csv.reader([lines[i].lstrip("\ufeff")]))
        j = i + 1
        while j < len(lines) and lines[j].strip() and not lines[j].startswith("#"):
            j += 1
        for row in csv.reader(io.StringIO("\n".join(lines[i + 1:j]))):
            for k, cell in enumerate(row):
                out.append((cell, k < len(header) and bool(PCT_COLUMN.search(header[k]))))
        i = j
    return out


class _Sorted:
    def __init__(self, values: set[float]):
        self.values = sorted(values)

    def has(self, value: float, tol: float) -> bool:
        i = bisect.bisect_left(self.values, value - tol - 1e-9)
        return i < len(self.values) and self.values[i] <= value + tol + 1e-9


class Sources:
    """The numbers an answer may state, by sign and by whether they can be percentages, sorted for fast lookup."""

    def __init__(self, texts: list[str]):
        sets = {(kind, sign): set() for kind in ("any", "pct") for sign in ("", "-", "+")}
        self.written: set[tuple[float, int]] = set()
        for t in texts:
            for piece, share_column in _pieces(t):
                for n in _numbers(piece):
                    if n.literal:
                        self.written.add((abs(n.literal[0]), n.literal[1]))
                    for v, _, need in n.readings:
                        if need is not None:  # a source's "17,255" is 17255, never 17 and 255 nor 17.255
                            continue
                        signs = ("", "-") if n.sign == "-" else ("", "+")
                        kinds = ["any"] + (["pct"] if n.percent or n.decimals or share_column else [])
                        for kind in kinds:
                            for s in signs:
                                sets[(kind, s)].add(abs(v))
                        if n.decimals and 0 < abs(v) <= 1:  # a fraction, 0.645 for 64.5 %
                            for s in signs:
                                sets[("pct", s)].add(abs(v) * 100)
                        if v == 0:
                            for kind in kinds:
                                sets[(kind, "-")].add(0.0)
                                sets[(kind, "+")].add(0.0)
        self.lists = {k: _Sorted(v) for k, v in sets.items()}

    def has_number(self, n: _Number) -> bool:
        kind = "pct" if n.percent else "any"
        for v, tol, need in n.readings:
            if need is not None:
                if (round(abs(v), need), need) in self.written:
                    return True
            elif self.lists[(kind, n.sign)].has(abs(v), tol):
                return True
        return False

    def has(self, value: float, tol: float) -> bool:
        """Whether a plain number (no sign, not a percentage) is among the sources."""
        return self.lists[("any", "")].has(abs(value), tol)


def check(answer: str, sources: list[str], unchecked: list[str] | None = None) -> dict:
    """Look for each figure of the answer in the sources (this question's tool outputs).

    unchecked: texts that may contain a figure but cannot vouch for it (the question, earlier turns, the instructions).
    Returns {checked: numbers looked for, skipped: numbers not checked (small whole numbers and years),
    unverified: found nowhere, from_question: found only in the unchecked texts (both lists as written),
    ok: every number looked for was found in the sources}."""
    src, other = Sources(sources), Sources(unchecked or [])
    checked, skipped, unverified, from_question = 0, 0, [], []
    for n in _numbers(answer):
        if n.skipped:
            skipped += 1
            continue
        checked += 1
        written = n.sign + n.written
        if src.has_number(n) or written in unverified + from_question:
            continue
        (from_question if other.has_number(n) else unverified).append(written)
    return {"checked": checked, "skipped": skipped, "unverified": unverified, "from_question": from_question,
            "ok": not unverified and not from_question}
