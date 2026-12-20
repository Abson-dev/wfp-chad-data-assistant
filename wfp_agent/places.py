"""The places a question can name with "@" in the web app's question box: the regions of the indicator tables.

Names and codes only, read from the table the indicator tools read (never a value, never a household). The tables go
no lower than the region, so every place is a region. A place the browser sends back is checked against this list:
an unknown code is dropped and never echoed; a known one becomes one line before the question given to the model.
"""
from __future__ import annotations

import re

from . import tools
from .followups import language

LEVELS = {"region": ("region", "région")}
PREFIX = ("[Place selected: {name} ({level})]", "[Lieu choisi : {name} ({level})]")


def code_of(name: str) -> str:
    """A stable code for a place name: ASCII, lower case, words joined by hyphens ("Guéra" -> "guera")."""
    return re.sub(r"[^a-z0-9]+", "-", tools._plain(name)).strip("-")


def known() -> list[dict]:
    """The places of the tables, sorted by name: {code, name, level}."""
    t = tools._table("indicators.csv")
    names = sorted({str(g) for g in t.loc[t["breakdown"] == "region", "group"].dropna()}, key=tools._plain)
    return [{"code": code_of(n), "name": n, "level": "region"} for n in names]


def find(code: object) -> dict | None:
    """The known place with this code, or None (not a string, unknown, or no tables)."""
    if not isinstance(code, str) or not code or len(code) > 80:
        return None
    try:
        return next((p for p in known() if p["code"] == code), None)
    except FileNotFoundError:
        return None


def prefixed(question: str, place: dict | None) -> str:
    """The question as the model reads it: one line naming the chosen place first, in the language of the question."""
    if not place:
        return question
    fr = language(question) == "fr"
    level = LEVELS.get(place["level"], (place["level"], place["level"]))[fr]
    return PREFIX[fr].format(name=place["name"], level=level) + "\n" + question
