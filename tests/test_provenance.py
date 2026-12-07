"""Where an answer and a published result come from: the data version (build date and fingerprint of the tables), the
assistant's version and commit, demo or real data, the tool and its arguments, the rounds covered and the coverage
notes, shown under each answer and each published table."""
import re
import shutil

import pytest
from scripted_model import ScriptedClient
from webutil import scripted, signed_in, sse

import ask
import build_agent_data
from wfp_agent import agent as agent_mod
from wfp_agent import tools
from wfp_agent.agent import WfpAgent, agent_commit, coverage, provenance

HEX = re.compile(r"^[0-9a-f]{64}$")


# ---- The data version -----------------------------------------------------------------------------------------

def test_the_build_records_a_fingerprint_of_the_tables(tmp_path):
    info = tools.build_info()
    assert HEX.match(info["tables_fingerprint"])
    # The fingerprint depends on the tables only, not on the build date: rebuilt from the same tables, it is the same.
    assert build_agent_data.fingerprint(tools.DATA) == info["tables_fingerprint"]
    copy = tmp_path / "data"
    shutil.copytree(tools.DATA, copy)
    (copy / "build_info.json").write_text("{}", encoding="utf-8")
    assert build_agent_data.fingerprint(copy) == info["tables_fingerprint"]
    with open(copy / "rounds.csv", "a", encoding="utf-8") as f:
        f.write("\n")
    assert build_agent_data.fingerprint(copy) != info["tables_fingerprint"]


# ---- The assistant's version -------------------------------------------------------------------------------------

@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    monkeypatch.delenv("WFP_AGENT_COMMIT", raising=False)
    monkeypatch.setattr(tools, "AGENT_DIR", tmp_path)
    agent_commit.cache_clear()
    yield tmp_path / ".git"
    agent_commit.cache_clear()


def test_the_commit_is_read_from_git_without_running_git(fake_repo):
    sha = "a" * 40
    (fake_repo / "refs" / "heads").mkdir(parents=True)
    (fake_repo / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (fake_repo / "refs" / "heads" / "main").write_text(sha + "\n", encoding="utf-8")
    assert agent_commit() == sha


def test_the_commit_of_a_packed_ref_or_a_detached_head(fake_repo):
    fake_repo.mkdir()
    (fake_repo / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (fake_repo / "packed-refs").write_text("# pack-refs\n" + "b" * 40 + " refs/heads/main\n", encoding="utf-8")
    assert agent_commit() == "b" * 40
    agent_commit.cache_clear()
    (fake_repo / "HEAD").write_text("c" * 40 + "\n", encoding="utf-8")
    assert agent_commit() == "c" * 40


def test_the_commit_of_a_worktree(fake_repo, tmp_path):
    common = tmp_path / "main.git"
    wt = common / "worktrees" / "w"
    wt.mkdir(parents=True)
    (common / "refs" / "heads").mkdir(parents=True)
    (common / "refs" / "heads" / "b").write_text("d" * 40, encoding="utf-8")
    (wt / "HEAD").write_text("ref: refs/heads/b\n", encoding="utf-8")
    (wt / "commondir").write_text("../..\n", encoding="utf-8")
    fake_repo.write_text(f"gitdir: {wt}\n", encoding="utf-8")
    assert agent_commit() == "d" * 40


def test_the_commit_without_git_is_unknown_or_set_by_the_installer(fake_repo, monkeypatch):
    assert agent_commit() == "unknown"
    agent_commit.cache_clear()
    monkeypatch.setenv("WFP_AGENT_COMMIT", "e" * 40)
    assert agent_commit() == "e" * 40


# ---- What an answer carries --------------------------------------------------------------------------------------

def test_the_provenance_names_versions_and_rounds_never_values():
    tools.compare_rounds.call({"indicator": "fcs_pb", "round_a": "R08", "round_b": "R10"})
    p = provenance(tools.RESULTS)
    labels = tools._table("rounds.csv").set_index("round_id")["round"]
    assert p["rounds"] == [f"R08 ({labels['R08']})", f"R10 ({labels['R10']})"]
    assert p["data_mode"] == "demo" and p["agent_version"] and p["agent_commit"]
    assert HEX.match(p["data"]["tables_fingerprint"]) and p["data"]["merged_file"] and p["data"]["built_at"]
    # No figure of the data: the counts of the merged file are on the "Rounds and data" page, not in the provenance.
    assert not {"households", "columns"} & set(p["data"])


def test_the_coverage_reads_round_ids_round_arguments_and_years():
    import pandas as pd

    c = coverage([(pd.DataFrame({"round_id": ["R10", "R01"]}), {}), (pd.DataFrame({"year": [2022, 2019]}), {"round_a": "R05"})])
    assert [r.split()[0] for r in c["rounds"]] == ["R01", "R05", "R10"] and c["periods"] == ["2019", "2022"]


def test_the_answer_and_its_published_table_carry_their_provenance():
    a = WfpAgent(client=ScriptedClient([[("get_indicator", {"indicator": "fcs_pb", "rounds": "R09,R10"})],
                                        [("publish_result", {"result_id": "R1"})]], "Done.")).ask("FCS?")
    assert [r.split()[0] for r in a.provenance["rounds"]] == ["R09", "R10"]
    pub = a.published["provenance"]
    assert pub["tool"] == "get_indicator" and pub["args"] == {"indicator": "fcs_pb", "breakdown": "national", "rounds": "R09,R10"}
    assert [r.split()[0] for r in pub["rounds"]] == ["R09", "R10"]
    assert any("SYNTHETIC" in n for n in pub["notes"])  # the tool result's own cautions
    assert pub["data_mode"] == "demo" and pub["agent_commit"] == a.provenance["agent_commit"]
    assert pub["data"] == a.provenance["data"]


def test_a_table_shown_without_publish_result_carries_its_provenance_too():
    a = WfpAgent(client=ScriptedClient([[("rank_regions", {"indicator": "fcs_pb", "round_id": "R10"})]], "Done.")).ask("?")
    assert a.published["provenance"]["tool"] == "rank_regions" and a.published["provenance"]["rounds"][0].startswith("R10")


def test_the_web_answer_the_example_and_the_about_page_carry_it(tmp_path):
    c = signed_in(tmp_path, scripted([[("get_indicator", {"indicator": "lcs_em"})], [("publish_result", {"result_id": "R1"})]]))
    last = sse(c.post("/api/chat/stream", json={"question": "LCS?"}))[-1]
    assert last["provenance"]["data_mode"] == "demo" and last["provenance"]["rounds"]
    assert last["published"]["provenance"]["tool"] == "get_indicator"
    e = c.post("/api/example").json()["turn"]
    assert e["provenance"]["rounds"] and e["published"]["provenance"]["tool"] == "profile_indicator"
    about = c.get("/api/about").json()
    assert about["agent"]["version"] and about["agent"]["commit"] and HEX.match(about["data"]["tables_fingerprint"])


def test_the_command_line_prints_the_provenance(capsys):
    a = WfpAgent(client=ScriptedClient([[("list_rounds", {})]], "Done.")).ask("Rounds?")
    ask.show(a, sources=False)
    out = capsys.readouterr().out
    assert "Provenance: synthetic demo data; merged file" in out and "fingerprint " + tools.build_info()["tables_fingerprint"][:12] in out
    assert "commit " + agent_mod.agent_commit()[:7] in out
