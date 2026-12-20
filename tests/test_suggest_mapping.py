"""The draft mapping of a new round: scan_round.py (metadata only), suggest_mapping and its backtest."""
import os
from pathlib import Path

import backtest_mapping
import pandas as pd
import pytest

import scan_round
from wfp_agent import agreement, tools

DATA = Path(os.environ["WFP_AGENT_DATA"])


def test_the_demo_round_is_scanned_with_names_labels_and_types_only():
    scan = pd.read_csv(DATA / "new_rounds" / "R11.csv")
    assert list(scan.columns) == ["variable", "label", "type", "n_codes"]


def test_unchanged_names_come_first_and_renamed_columns_are_found(rows):
    t, out = rows(tools.suggest_mapping, new_round="R11", family="Household")
    first = t.groupby("variable").head(1).set_index("variable")
    assert first.loc["HHHSex", "candidate"] == "HHHSex" and first.loc["HHHSex", "match"] == "same name"
    # HHSize was renamed: found by its question label.
    assert first.loc["HHSize", "candidate"] == "taille_menage" and first.loc["HHSize", "match"] == "similar label"
    assert first.loc["HHSize", "last_source"] == "HHSize" and first.loc["HHSize", "last_round"] == "R10"
    assert "DRAFT" in out and "nothing was changed" in out
    assert tools.DRAFT_CAUTION in tools.question_cautions()


def test_the_closer_question_beats_a_neighbour(rows):
    t, _ = rows(tools.suggest_mapping, new_round="R11", family="shocks")
    assert list(t["candidate"])[:2] == ["choc_secheresse_12m", "choc_inondation_12m"]


def test_one_variable_and_accents_and_case_in_the_family(rows):
    t, _ = rows(tools.suggest_mapping, new_round="r11", variable="mktaccess")
    assert list(t["candidate"]) == ["acces_marche_2"] and t["type_as_before"].iloc[0] == "yes"
    t, _ = rows(tools.suggest_mapping, new_round="R11", family="Food consumption")
    assert set(t["variable"]) == {"FCS", "FCSStap_days"}


def test_only_earlier_rounds_are_used():
    cw = tools._table("crosswalk.csv")
    scan = pd.DataFrame([{"variable": "acces_marche", "label": "Accès au marché", "type": "double", "n_codes": 3}])
    # Before R07 MktAccess was never asked: nothing to compare with.
    assert tools.suggest_candidates(scan, cw, "MktAccess", "R07").empty
    assert list(tools.suggest_candidates(scan, cw, "MktAccess", "R08")["candidate"]) == ["acces_marche"]


def test_refusals_say_what_to_do():
    assert "not a round id" in tools.suggest_mapping.call({"new_round": "../../etc", "family": "rCSI"})
    assert "scan_round.py" in tools.suggest_mapping.call({"new_round": "R12", "family": "rCSI"})
    assert "Give a family or a variable" in tools.suggest_mapping.call({"new_round": "R11"})
    assert "No family" in tools.suggest_mapping.call({"new_round": "R11", "family": "nothing like it"})
    assert "No harmonised variable" in tools.suggest_mapping.call({"new_round": "R11", "variable": "Nope"})


def test_it_is_served_over_mcp_and_the_cli():
    assert "suggest_mapping" in {t.name for t in tools.TOOLS}
    from wfp_cli import CLI_TOOLS

    assert "suggest_mapping" in CLI_TOOLS


def test_name_parts_and_similarity():
    assert tools._name_tokens("choc_secheresse_12m") == {"choc", "secheresse", "12m"}
    assert tools._name_tokens("rCSIBorrow") == {"csi", "borrow"}
    assert tools._similar({"a", "b"}, {"a", "b"}) == 1 and tools._similar({"a"}, set()) == 0
    assert tools._sources("x1|x2") == ["x1", "x2"] and tools._sources(float("nan")) == []


def test_backtest_on_the_demo_finds_every_source():
    rows_ = backtest_mapping.backtest(tools._table("crosswalk.csv"), tools.suggest_candidates, tools._sources)
    assert rows_ and all(r["first"] == r["tried"] for r in rows_)
    text = backtest_mapping.report(rows_, "demo")
    assert "| All |" in text and "HHSize" not in text  # rates and counts only


def test_scan_writes_no_value_label(tmp_path):
    pyreadstat = pytest.importorskip("pyreadstat")
    df = pd.DataFrame({"sexe": [1.0, 2.0], "village": ["Abc", "Def"]})
    path = tmp_path / "invented.sav"
    pyreadstat.write_sav(df, str(path), column_labels={"sexe": "Sexe du chef <b>de</b> ménage", "village": "Village"},
                         variable_value_labels={"sexe": {1.0: "Homme", 2.0: "Femme"}})
    rows_ = scan_round.scan(path)
    assert rows_ == [{"variable": "sexe", "label": "Sexe du chef de ménage", "type": "double", "n_codes": 2},
                     {"variable": "village", "label": "Village", "type": "string", "n_codes": 0}]
    out = scan_round.write(rows_, "R11", tmp_path / "data").read_text(encoding="utf-8")
    assert "Homme" not in out and "Abc" not in out


def test_scan_refuses_without_agreement_or_with_demo_mixups(tmp_path, monkeypatch):
    f = tmp_path / "x.sav"
    f.write_bytes(b"")
    with pytest.raises(SystemExit, match="R11"):
        scan_round.main([str(f), "11"])
    # The demo tables take only an invented file, said so with --demo.
    monkeypatch.setattr(scan_round, "DATA", DATA)
    with pytest.raises(SystemExit, match="--demo"):
        scan_round.main([str(f), "R11"])
    # Real tables need the agreement.
    real = tmp_path / "real"
    real.mkdir()
    monkeypatch.setattr(scan_round, "DATA", real)
    monkeypatch.setenv(agreement.ENV, str(tmp_path / "none.json"))
    with pytest.raises(SystemExit, match="agreement"):
        scan_round.main([str(f), "R11"])
    with pytest.raises(SystemExit, match="demo tables only"):
        scan_round.main([str(f), "R11", "--demo"])
