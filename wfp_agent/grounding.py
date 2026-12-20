"""Check that every figure in an answer comes from the tool results.

The design follows IFPRI's RIAPA-AI (Discussion Paper 2424, 2026): the model's narrative must rest only on numbers the
deterministic engine produced. Here the engine is the dashboard's aggregate tables, and this module checks the
answer after the model has written it. It extracts every number the answer states and looks for it, at the
precision the answer gives, among the numbers of this question's tool outputs. Only these are sources.

The question, the earlier turns of the conversation and the instructions are not sources: a number the user wrote,
or one repeated from an earlier answer (whose tool results are not kept), was not produced by the tools of this
question. A number found only there is reported apart ("found only in the question, an earlier answer or the
instructions"); a number found nowhere is unverified. The text the document tools returned (reference documents, WFP's
documents) is a source of another kind: a number found there and not in the data's tool results is a document's
figure, reported apart ("from documents"), never counted as a verified figure of the data. It is a warning, not a proof: a number can be found by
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
  points" is a normal way to write -3.2 (the direction of a stated change is checked apart, below).
- Tolerance: rounded to what is written (an integer within 0.5, one decimal within 0.05...).

Units. A source value is a percentage when it is written with "%", sits in a column whose name says it is a share
(pct, percent, share, rate), or sits in a value column of an indicator table whose unit is "%" (the "# <label> (%)"
line the indicator tools print above the table). It is a count when it sits in a column of counts (households,
recipients, answered, rows...) or is written before a count noun. Otherwise its unit is not known.
- A percentage of the answer ("45 %", "45 percent", "45 pour cent") is compared with the percentages, then with the
  values of unknown unit that can be percentages (written with decimals, or fractions from 0 to 1 times 100). Found
  only among the latter, it is verified but counted as "unit not checked". It is never verified by a whole number
  of unknown unit.
- A count of the answer ("45 households", "45 ménages", "12 cases") is compared with the counts, then with the
  values of unknown unit (unit not checked).
- A figure in points is compared with the percentages and the values of unknown unit (unit not checked).
- A percentage or a figure in points found only among the counts, or a count found only among the percentages, is
  a unit mismatch, reported apart: the number is in the tool results, but not as what the answer says it is.

Direction. A sentence that states a change between two figures ("from X to Y", "de X à Y", "passé de X à Y",
"X → Y") with a direction word (rose, increased, up, grew, hausse, augmenté, progressé; fell, decreased, dropped,
down, declined, baisse, diminué, reculé) is a direction mismatch when the word contradicts the order of the two
figures, or when the two figures are equal. The check is conservative: what is unclear is left unchecked, never
reported. It is left unchecked when the sentence has more or fewer than two checked figures; when its clause has
words of both directions, no direction word, or a negation; when the two figures sit in different clauses (split at
";", "and", "et", "while", "but", "mais", "alors que"...); for a relative change ("by 3 points", "de 3 points à",
or "en baisse de 3 % à 41 %", where "de" may mean "by"); and when a percentage is set against a count. Words such
as improved or worsened, and the size of a change, are not checked.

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
SPACES = r"    "  # for a regex class: space, no-break, narrow no-break and thin spaces
NUMBER = re.compile(
    r"(?<![\w.,])"
    r"(?P<int>(?P<cgroup>[1-9]\d{0,2}(?:,\d{3})+)(?!\d)"
    rf"|(?P<sgroup>[1-9]\d{{0,2}}(?:[{SPACES}]\d{{3}})+)(?!\d)"
    r"|(?P<dgroup>[1-9]\d{0,2}(?:\.\d{3}){2,})(?!\d)"
    r"|\d+)"
    r"(?:(?P<sep>[.,])(?P<dec>\d+))?"
    r"(?:[  ]?(?P<scale>milliards?|billions?|bn|millions?|mn|M|k)(?![A-Za-zÀ-ÿ]))?"
)
COUNT_WORDS = (r"décès|deaths?|cas|cases?|ménages?|households?|personnes?|people|persons?|enfants?|children|child|femmes?"
               r"|women|woman")
COUNT_NOUN = re.compile(rf"\s*(?:%|percent\b|per cent\b|pour cent\b|(?:{COUNT_WORDS})\b)", re.IGNORECASE)
COUNTED = re.compile(rf"\s*(?:{COUNT_WORDS})\b", re.IGNORECASE)
PERCENT = re.compile(r"\s*(?:%|percent\b|per cent\b|pour cent\b)", re.IGNORECASE)
POINTS = re.compile(r"\s*(?:percentage points?|points?|pts?|pp)\b", re.IGNORECASE)
# A header line of a table the tools return as CSV: column names only.
CSV_HEADER = re.compile(r"^﻿?[A-Za-z_][^,]*(?:,[A-Za-z_][^,]*)+$")
PCT_COLUMN = re.compile(r"pct|percent|share|rate|%", re.IGNORECASE)
# Columns of counts in the tool tables (households, recipients, rows of a file...): never percentages.
COUNT_COLUMN = re.compile(
    r"^(?:households(?:_\w+)?|\w+_households|recipients|answered|asked|participants|persons|with_cost|with_total|yes|no"
    r"|dont_know|lines(?:_with_amount)?|districts|matched|master_only|using_only|master_before|using_duplicates"
    r"|round_total|compared|same|raw_answered|merged_answered|\w*_rows|duplicates_removed|empty_removed|\w+_code_total"
    r"|columns_added)$", re.IGNORECASE)
# The line an indicator tool prints above its table, "# <label> (%)...": the value columns of the table below are
# percentages, and their changes and gaps are in points.
PCT_TABLE = re.compile(r"^#.*\((?:%|percent|per cent)\)")
VALUE_COLUMN = re.compile(r"^(?:as_merged|with_corrections|value|value_[ab]|all_surveyed|change|change_since_previous|gap)$")
SCALES = {"milliard": 1e9, "milliards": 1e9, "billion": 1e9, "billions": 1e9, "bn": 1e9,
          "million": 1e6, "millions": 1e6, "mn": 1e6, "M": 1e6, "k": 1e3}
GROUPED = re.compile(rf"(?<![\d.,])[1-9]\d{{0,2}}(?:[{SPACES}]\d{{3}})+(?!\d)")

# What the sources say of one figure of the answer.
FOUND, UNIT_UNCHECKED, UNIT_MISMATCH, MISSING = "found", "unit not checked", "unit mismatch", "missing"


def join_thousands(text: str) -> str:
    """Remove the spaces inside groups of thousands ("17 255" -> "17255"), leaving "2022 312" as it is."""
    return GROUPED.sub(lambda m: re.sub(f"[{SPACES}]", "", m.group(0)), text or "")


class _Number:
    """One number as written: its readings (value, tolerance, decimals a source must write it with or None), its sign,
    its unit as written (pct, points, count or None), its place in the text, and whether it is skipped (a small whole
    number or a year)."""

    def __init__(self, m: re.Match, text: str):
        self.written = m.group(0).strip()
        self.start, self.end = m.start(), m.end()
        whole, sep, dec, scale_word = m["int"], m["sep"], m["dec"], m["scale"]
        scale = SCALES.get(scale_word or "", 1.0)
        after = text[m.end():m.end() + 30]
        self.percent = bool(PERCENT.match(after))
        self.unit = "pct" if self.percent else "points" if POINTS.match(after) else "count" if COUNTED.match(after) else None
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

    def values(self) -> list[float]:
        """Every reading, signed."""
        return [-v if self.sign == "-" else v for v, _, _ in self.readings]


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


def _column_unit(name: str, pct_table: bool) -> str | None:
    if PCT_COLUMN.search(name):
        return "pct"
    if COUNT_COLUMN.match(name):
        return "count"
    if pct_table and VALUE_COLUMN.match(name):
        return "pct"
    return None


def _pieces(text: str) -> list[tuple[str, str | None]]:
    """Split a tool output into prose and table cells: (text, unit of its column: pct, count or None). The rows under
    a CSV header are read cell by cell (a cell with a comma is quoted, so it stays whole); everything else is prose."""
    out: list[tuple[str, str | None]] = []
    lines = (text or "").splitlines()
    i, pct_table = 0, False
    while i < len(lines):
        if not CSV_HEADER.match(lines[i]):
            pct_table = pct_table or bool(PCT_TABLE.match(lines[i]))
            out.append((lines[i], None))
            i += 1
            continue
        header = next(csv.reader([lines[i].lstrip("﻿")]))
        units = [_column_unit(h.strip(), pct_table) for h in header]
        j = i + 1
        while j < len(lines) and lines[j].strip() and not lines[j].startswith("#"):
            j += 1
        for row in csv.reader(io.StringIO("\n".join(lines[i + 1:j]))):
            for k, cell in enumerate(row):
                out.append((cell, units[k] if k < len(units) else None))
        i, pct_table = j, False
    return out


class _Sorted:
    def __init__(self, values: set[float]):
        self.values = sorted(values)

    def has(self, value: float, tol: float) -> bool:
        i = bisect.bisect_left(self.values, value - tol - 1e-9)
        return i < len(self.values) and self.values[i] <= value + tol + 1e-9


# The sets of source values: by unit (pct, count, other = unknown), and the values that a percentage of the answer
# may match (pct_as_pct: the percentages; other_as_pct: values of unknown unit that can be percentages).
KINDS = ("pct", "count", "other", "pct_as_pct", "other_as_pct")
# Where a figure of the answer is looked for, by its unit as written, in order, and what a match there means.
LOOKUP = {
    "pct": (("pct_as_pct", FOUND), ("other_as_pct", UNIT_UNCHECKED), ("count", UNIT_MISMATCH)),
    "points": (("pct", FOUND), ("other", UNIT_UNCHECKED), ("count", UNIT_MISMATCH)),
    "count": (("count", FOUND), ("other", UNIT_UNCHECKED), ("pct", UNIT_MISMATCH)),
    None: (("pct", FOUND), ("count", FOUND), ("other", FOUND)),
}


class Sources:
    """The numbers an answer may state, by sign and by unit, sorted for fast lookup."""

    def __init__(self, texts: list[str]):
        sets = {(kind, sign): set() for kind in KINDS for sign in ("", "-", "+")}
        self.written: set[tuple[float, int]] = set()
        for t in texts:
            for piece, column_unit in _pieces(t):
                for n in _numbers(piece):
                    if n.literal:
                        self.written.add((abs(n.literal[0]), n.literal[1]))
                    kind = column_unit or (n.unit if n.unit in ("pct", "count") else "other")
                    for v, _, need in n.readings:
                        if need is not None:  # a source's "17,255" is 17255, never 17 and 255 nor 17.255
                            continue
                        a = abs(v)
                        signs = ("", "-", "+") if v == 0 else ("", "-") if n.sign == "-" else ("", "+")
                        as_pct = [a] if kind == "pct" or (kind == "other" and n.decimals) else []
                        if n.decimals and 0 < a <= 1 and kind != "count":  # a fraction, 0.645 for 64.5 %
                            as_pct.append(a * 100)
                        for s in signs:
                            sets[(kind, s)].add(a)
                            if kind != "count":
                                sets[(f"{kind}_as_pct", s)].update(as_pct)
        self.lists = {k: _Sorted(v) for k, v in sets.items()}

    def find(self, n: _Number) -> str:
        """FOUND, UNIT_UNCHECKED (found only among values of unknown unit), UNIT_MISMATCH (found only as a value of
        another unit) or MISSING."""
        for kind, meaning in LOOKUP[n.unit]:
            if any(need is None and self.lists[(kind, n.sign)].has(abs(v), tol) for v, tol, need in n.readings):
                return meaning
        if any(need is not None and (round(abs(v), need), need) in self.written for v, _, need in n.readings):
            return UNIT_UNCHECKED if n.unit else FOUND
        return MISSING

    def has_number(self, n: _Number) -> bool:
        return self.find(n) in (FOUND, UNIT_UNCHECKED)


# ---- The direction of a stated change ----------------------------------------------------------------------------

UP = re.compile(r"\b(?:ris(?:e|es|en|ing)|rose|increas(?:e|ed|es|ing)|gr(?:ew|ow|ows|own|owing)|climb(?:s|ed|ing)?"
                r"|(?:went|goes|go|gone|is|was|were|are|moved|edged) up|up from|hausses?|augment\w*"
                r"|progress(?:é|ée|és|ées|e|ent|ion)|accru\w*)\b", re.IGNORECASE)
DOWN = re.compile(r"\b(?:fall(?:s|en|ing)?|fell|decreas(?:e|ed|es|ing)|drop(?:s|ped|ping)?|declin(?:e|ed|es|ing)"
                  r"|(?:went|goes|go|gone|is|was|were|are|moved|edged) down|down from|baisses?|baiss[éeè]\w*"
                  r"|diminu\w*|recul\w*|chut\w*)\b", re.IGNORECASE)
NEGATION = re.compile(r"\b(?:not|never|no longer|neither|nor|without|pas|jamais|sans|ni)\b|n't", re.IGNORECASE)
# Where a clause ends: the two figures of a change and its direction word must be in the same clause.
CLAUSE_END = re.compile(r";|:|\b(?:and|et|while|whereas|but|although|though|however|mais|alors que|tandis que|cependant"
                        r"|toutefois)\b", re.IGNORECASE)
_ABOUT = r"(?:(?:about|around|roughly|nearly|almost|environ|près de|presque)\s+)?"
FROM = re.compile(rf"\b(?:from|de)\s+{_ABOUT}$", re.IGNORECASE)
TO = re.compile(rf"\b(?:to|à)\s+{_ABOUT}$", re.IGNORECASE)
ARROW = re.compile(r"(?:→|->|=>|⟶|➔|➝)\s*$")
# "en baisse de 3 % à 41 %": this "de" may mean "by" (a relative change), so the sentence is not checked.
BY_DE = re.compile(rf"(?:hausses?|baisses?|augment\w*|diminu\w*|recul\w*|progress\w*|chut\w*|baiss\w*|accru\w*)\s+de\s+"
                   rf"{_ABOUT}$", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def _clause(text: str, start: int, end: int) -> str | None:
    """The clause of text that holds text[start:end], or None when a clause ends inside it."""
    cut_before, cut_after = 0, len(text)
    for m in CLAUSE_END.finditer(text):
        if m.end() <= start:
            cut_before = m.end()
        elif m.start() >= end:
            cut_after = m.start()
            break
        else:
            return None
    return text[cut_before:cut_after]


def _direction(sentence: str) -> dict | None:
    """A direction mismatch in one sentence, or None (no mismatch, or nothing that can be checked safely)."""
    text = DATE.sub(" ", sentence)
    nums = [n for n in _numbers(text) if not n.skipped]
    if len(nums) != 2:
        return None
    x, y = nums
    before = text[:x.start - (1 if x.sign else 0)]
    between = text[x.end:y.start - (1 if y.sign else 0)]
    from_to = bool(FROM.search(before)) and len(between) <= 80 and bool(TO.search(between))
    arrow = len(between) <= 40 and bool(ARROW.search(between))
    if not (from_to or arrow) or (from_to and (BY_DE.search(before) or x.unit == "points")):
        return None
    if {x.unit, y.unit} == {"pct", "count"}:
        return None
    clause = _clause(text, x.start, y.end)
    if clause is None or NEGATION.search(clause):
        return None
    up, down = bool(UP.search(clause)), bool(DOWN.search(clause))
    if up == down:
        return None
    # Every reading of an ambiguous figure ("1,747") must contradict the word; two figures written alike are read
    # alike (both in thousands, or both with a decimal comma).
    xs, ys = x.values(), y.values()
    pairs = list(zip(xs, ys, strict=True)) if len(xs) == len(ys) else [(a, b) for a in xs for b in ys]
    if up and all(b <= a for a, b in pairs) or down and all(b >= a for a, b in pairs):
        return {"sentence": sentence.strip()[:300], "from": x.sign + x.written, "to": y.sign + y.written,
                "says": "rise" if up else "fall"}
    return None


def direction_mismatches(answer: str) -> list[dict]:
    """The sentences of the answer whose direction word contradicts the change they state between two figures:
    {sentence, from, to, says: rise or fall}. Table rows are not read."""
    out = []
    for sentence in SENTENCE.split(answer or ""):
        if "|" in sentence or not sentence.strip():
            continue
        if found := _direction(sentence):
            out.append(found)
    return out


def check(answer: str, sources: list[str], unchecked: list[str] | None = None, documents: list[str] | None = None) -> dict:
    """Look for each figure of the answer in the sources (this question's tool outputs), and check the direction of
    the changes it states.

    unchecked: texts that may contain a figure but cannot vouch for it (the question, earlier turns, the instructions).
    documents: what the document tools returned; a figure found there and not in the sources is a document's figure.
    Returns {checked: numbers looked for, skipped: numbers not checked (small whole numbers and years),
    verified: found in the sources (as written, once each), unverified: found nowhere, from_question: found only in the
    unchecked texts, unit_mismatch: found only as a value of another unit (the four lists as written), unit_unchecked:
    how many figures written with a unit were found only among values of unknown unit, from_documents: found in the
    documents' text and not in the data's tool results (as written; not an error, not a verified figure of the data),
    documents_checked: how many figures were so found,
    direction_mismatch: the sentences whose direction word contradicts their figures (direction_mismatches),
    ok: every number looked for was found in the sources or the documents, with no mismatch}."""
    src, other, docs = Sources(sources), Sources(unchecked or []), Sources(documents or [])
    checked, skipped, unit_unchecked, documents_checked = 0, 0, 0, 0
    verified: list[str] = []
    unverified: list[str] = []
    from_documents: list[str] = []
    from_question: list[str] = []
    unit_mismatch: list[str] = []
    for n in _numbers(answer):
        if n.skipped:
            skipped += 1
            continue
        checked += 1
        found = src.find(n)
        written = n.sign + n.written
        if found in (FOUND, UNIT_UNCHECKED):
            unit_unchecked += found == UNIT_UNCHECKED
            if written not in verified:
                verified.append(written)
            continue
        if documents and docs.find(n) == FOUND:
            documents_checked += 1
            if written not in from_documents:
                from_documents.append(written)
            continue
        if written in unverified + from_question + unit_mismatch:
            continue
        if found == UNIT_MISMATCH:
            unit_mismatch.append(written)
        else:
            (from_question if other.has_number(n) else unverified).append(written)
    directions = direction_mismatches(answer)
    return {"checked": checked, "skipped": skipped, "verified": verified, "unverified": unverified,
            "from_question": from_question, "unit_mismatch": unit_mismatch, "unit_unchecked": unit_unchecked, "direction_mismatch": directions,
            "from_documents": from_documents, "documents_checked": documents_checked,
            "ok": not (unverified or from_question or unit_mismatch or directions)}


def problems(g: dict) -> list[str]:
    """The mismatches of a check, as sentences for the model to correct (direction and unit only)."""
    out = [f"\"{d['sentence']}\" says it {'rose' if d['says'] == 'rise' else 'fell'}, but the figures go from {d['from']} "
           f"to {d['to']}." for d in g.get("direction_mismatch") or []]
    out += [f"{w} is in the tool results only as a value of another unit (a count written as a percentage or points, "
            "or a percentage written as a count)." for w in g.get("unit_mismatch") or []]
    return out
