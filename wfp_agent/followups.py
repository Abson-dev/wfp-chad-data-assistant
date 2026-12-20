"""Suggested follow-up questions, built by the server from the tool calls of an answer, with no model call.

After a national trend, the same by region; after a regional ranking, the trend in the top region; after a comparison
of two rounds, the same comparison by region; after a document search, a data question on the same topic. Each
suggestion is a question that the tools can answer (indicators by round and region, rankings, comparisons, merge
traces, checks, data issues, assistance and costs). None asks for a cause, a forecast, a recommendation or a hidden
value, and none goes below the region. The names in them (indicator labels, rounds, regions) come from the tables.
"""
from __future__ import annotations

import re

import pandas as pd

from . import tools

MOST = 3
# Words that tell French from English, for a question of a few words. Accented letters count for French.
FRENCH = {"le", "la", "les", "des", "du", "une", "est", "sont", "quel", "quelle", "quels", "quelles", "comment", "dans",
          "entre", "pour", "par", "au", "aux", "ont", "ou", "sur", "avec", "combien", "pourquoi", "menages", "enquete",
          "enquetes", "evolue", "et", "en", "ce", "cette", "qui", "que", "pas", "plus"}
ENGLISH = {"the", "which", "what", "how", "is", "are", "of", "in", "did", "does", "do", "has", "have", "by", "and",
           "between", "households", "show", "was", "were", "for", "with", "from", "to", "why", "many", "much"}
ACCENTS = re.compile(r"[éèêëàâçùûôîï]", re.IGNORECASE)

# Document topics and the indicator domain of the tables that holds their data.
TOPICS = (("FCS", ("fcs", "food consumption", "consommation alimentaire", "sca")),
          ("rCSI", ("rcsi", "coping strateg", "strategies d adaptation", "strategies de survie", "adaptation alimentaire")),
          ("LCS", ("lcs", "livelihood", "moyens d existence", "subsistance")),
          ("Shocks", ("shock", "choc")),
          ("Resilience", ("resilience", "abi", "asset benefit")))

TEMPLATES = {
    "by_region": ("Which regions had the highest {label} in the {round}?",
                  "Quelles régions ont la valeur la plus élevée pour « {label} » à l'enquête {round} ?"),
    "region_trend": ("How did {label} change in {region} across the rounds?",
                     "Comment a évolué « {label} » dans la région {region} au fil des enquêtes ?"),
    "compare_by_region": ("Compare {label} by region between the {a} and the {b}.",
                          "Comparer « {label} » par région entre les enquêtes {a} et {b}."),
    "all_trend": ("How did {label} change across the rounds for all surveyed households?",
                  "Comment a évolué « {label} » pour l'ensemble des ménages enquêtés ?"),
    "trend": ("How has {label} changed across the rounds?",
              "Comment a évolué « {label} » au fil des enquêtes ?"),
    "variable_values": ("How is {variable} distributed in the merged file, round by round?",
                        "Quelle est la distribution de {variable} dans le fichier fusionné, enquête par enquête ?"),
    "variable_issues": ("Which data issues concern {variable}?",
                        "Quels problèmes de données concernent {variable} ?"),
    "variable_trace": ("How was {variable} merged across the rounds?",
                       "Comment {variable} a-t-il été fusionné d'une enquête à l'autre ?"),
    "open_issues": ("Which data issues are still open?", "Quels problèmes de données sont encore ouverts ?"),
    "failing_checks": ("Which validation checks fail or warn?", "Quels contrôles de validation échouent ou alertent ?"),
    "assistance_by_region": ("How does the share of households reporting {variable} vary by region?",
                             "Comment la part des ménages déclarant {variable} varie-t-elle selon la région ?"),
    "cost_by_region": ("What did WFP's assistance cost per household, by region?",
                       "Quel a été le coût de l'assistance du PAM par ménage, par région ?"),
    "cost_by_round": ("What did WFP's assistance cost per household, by round?",
                      "Quel a été le coût de l'assistance du PAM par ménage, par enquête ?"),
}


def _plain(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", tools._plain(s)).strip()


def language(question: str) -> str:
    """"fr" or "en", from the words of the question; English when it cannot tell."""
    words = _plain(question).split()
    fr = sum(w in FRENCH for w in words) + (2 if ACCENTS.search(question or "") else 0)
    en = sum(w in ENGLISH for w in words)
    return "fr" if fr > en else "en"


def _label(indicator: str, lang: str) -> str | None:
    """The indicator's label from the catalogue; in an English sentence its first letter is lower case (not in an
    acronym such as FCS or rCSI)."""
    try:
        label = tools._name(indicator)
    except (KeyError, FileNotFoundError):
        return None
    if lang == "en" and label[:1].isupper() and not label[1:2].isupper():
        label = label[0].lower() + label[1:]
    return label


def _rounds() -> pd.DataFrame:
    return tools._table("rounds.csv")[["round_id", "round", "series"]].reset_index(drop=True)


def _round_label(rid: str) -> str:
    r = _rounds().set_index("round_id")
    return str(r.loc[rid, "round"]) if rid in r.index else rid


def _previous(rid: str) -> str | None:
    """The round before rid in the same series (lean season or post-harvest), or None."""
    r = _rounds()
    if rid not in set(r["round_id"]):
        return None
    series = r.loc[r["round_id"] == rid, "series"].iloc[0]
    same = r[r["series"] == series]["round_id"].tolist()
    i = same.index(rid)
    return same[i - 1] if i > 0 else None


def _last_round(rows: pd.DataFrame, value: str) -> str | None:
    """The last round (in survey order) of a table with a value in the column `value`."""
    if "round_id" not in rows or value not in rows:
        return None
    order = {r: i for i, r in enumerate(_rounds()["round_id"])}
    ids = [r for r in rows.dropna(subset=[value])["round_id"].astype(str) if r in order]
    return max(ids, key=order.get) if ids else None


def _top(rows: pd.DataFrame, name: str, value: str) -> str | None:
    """The first named row with a value (hidden cells have none), in the order the tool sorted them."""
    if name not in rows or value not in rows:
        return None
    shown = rows.dropna(subset=[value])
    return str(shown[name].iloc[0]) if len(shown) else None


def _ideas(call: dict, rows: pd.DataFrame | None, lang: str) -> list[tuple[str, dict]]:
    """The follow-ups one tool call suggests: (template, its fields)."""
    tool, args = call.get("tool"), call.get("args") or {}
    ind = args.get("indicator") or ""
    label = _label(ind, lang) if ind else None
    out: list[tuple[str, dict]] = []
    if tool == "get_indicator" and label and rows is not None:
        last = _last_round(rows, "as_merged")
        if last is None:
            return []
        if args.get("breakdown", "national") == "national":
            out.append(("by_region", {"label": label, "round": _round_label(last)}))
            if prev := _previous(last):
                out.append(("compare_by_region", {"label": label, "a": _round_label(prev), "b": _round_label(last)}))
        else:
            out.append(("all_trend", {"label": label}))
            out.append(("by_region", {"label": label, "round": _round_label(last)}))
    elif tool == "profile_indicator" and label and rows is not None:
        if last := _last_round(rows, "value"):
            out.append(("by_region", {"label": label, "round": _round_label(last)}))
            if prev := _previous(last):
                out.append(("compare_by_region", {"label": label, "a": _round_label(prev), "b": _round_label(last)}))
    elif tool == "rank_regions" and label and rows is not None:
        rid = (tools._round_ids(str(args.get("round_id", ""))) or [""])[0]
        if top := _top(rows, "region", "value"):
            out.append(("region_trend", {"label": label, "region": top}))
        if prev := _previous(rid):
            out.append(("compare_by_region", {"label": label, "a": _round_label(prev), "b": _round_label(rid)}))
    elif tool == "compare_rounds" and label and rows is not None:
        a = (tools._round_ids(str(args.get("round_a", ""))) or [""])[0]
        b = (tools._round_ids(str(args.get("round_b", ""))) or [""])[0]
        if args.get("breakdown", "national") == "national":
            out.append(("compare_by_region", {"label": label, "a": _round_label(a), "b": _round_label(b)}))
        elif top := _top(rows, "group", "change"):
            out.append(("region_trend", {"label": label, "region": top}))
        out.append(("by_region", {"label": label, "round": _round_label(b)}))
    elif tool == "relate_indicators" and rows is not None:
        for key in ("indicator_x", "indicator_y"):
            if lab := _label(args.get(key, ""), lang):
                out.append(("all_trend", {"label": lab}))
    elif tool in ("trace_variable", "describe_variable", "compare_original") and args.get("variable"):
        v = str(args["variable"])
        if tool != "describe_variable":
            out.append(("variable_values", {"variable": v}))
        if tool != "trace_variable":
            out.append(("variable_trace", {"variable": v}))
        out.append(("variable_issues", {"variable": v}))
    elif tool == "get_validation_checks":
        out.append(("open_issues", {}))
    elif tool in ("search_data_issues", "get_merge_status"):
        out.append(("failing_checks", {}))
    elif tool == "get_assistance" and args.get("variable") and rows is not None and args.get("breakdown", "national") == "national":
        out.append(("assistance_by_region", {"variable": str(args["variable"])}))
    elif tool == "get_household_costs" and rows is not None:
        out.append(("cost_by_round" if args.get("view") == "region" else "cost_by_region", {}))
    elif tool == "get_costs" and rows is not None:
        out.append(("cost_by_round", {}))
    elif tool in ("search_documents", "list_documents"):
        topic = _plain(" ".join(str(args.get(k, "")) for k in ("query", "topic")))
        if lab := _topic_indicator(topic, lang):
            out.append(("trend", {"label": lab}))
    return out


def _topic_indicator(topic: str, lang: str) -> str | None:
    """The label of the first indicator of the tables' domain that a document query is about, or None."""
    words = f" {topic} "
    for domain, keys in TOPICS:
        if any(f" {k}" in words for k in keys):
            try:
                cat = tools._table("indicator_catalog.csv")
            except FileNotFoundError:
                return None
            ids = cat[cat["domain"].map(_plain) == _plain(domain)]["id"].tolist()
            return _label(ids[0], lang) if ids else None
    return None


def build(question: str, calls: list[dict], results: dict[str, dict] | None = None) -> list[str]:
    """Up to three follow-up questions for an answer, in the language of its question, from its tool calls (the most
    recent first) and the tables they returned (results: tools.RESULTS, for the top region or the last round). A call
    whose table did not come back (an error, too many rows) suggests nothing from its table."""
    lang = language(question)
    tables = list((results or {}).values())
    used: set[int] = set()
    seen = {_plain(question)}
    out: list[str] = []
    for call in reversed(calls or []):
        rows = None
        for i, r in enumerate(tables):
            if i not in used and r.get("tool") == call.get("tool") and (r.get("args") or {}) == (call.get("args") or {}):
                used.add(i)
                rows = r.get("rows")
                break
        try:
            ideas = _ideas(call, rows, lang)
        except (KeyError, IndexError, ValueError, FileNotFoundError):
            continue
        for name, fields in ideas:
            text = TEMPLATES[name][lang == "fr"].format(**fields)
            if _plain(text) not in seen:
                seen.add(_plain(text))
                out.append(text)
            if len(out) == MOST:
                return out
    return out
