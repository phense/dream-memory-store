"""Running dreams unattended: cost limits, stale dreams, token age, detached processes."""

import json
import os
import time

import dream_memory_store.cli as cli
import dream_memory_store.dream as dream_mod
from dream_memory_store import doctor
from dream_memory_store.cli import main
from dream_memory_store.dream import DreamOptions, Dreams
from dream_memory_store.sessions import Sessions

from test_dream import FakeRunner, setup  # noqa: F401  (fixture)

DEAD_PID = 999_999_999


def quiet(m):
    pass


def test_cost_limit_stops_between_agents_and_resume_continues(home, setup):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())  # 0.01 USD per analyzer
    dream = dreams.create(store["id"], ids, options=DreamOptions(
        in_place=True, group_size=1, max_cost_usd=0.025))
    done = dreams.run(dream["id"], progress=quiet)
    assert done["status"] == "failed" and done["error"]["type"] == "cost_limit"
    assert "dms dream resume" in done["error"]["message"]
    assert done["usage"]["agents"] == 3 and len(done["report"]["groups"]) == 3
    assert done["report"]["audit"]["files"] > 0  # audited although it stopped
    nxt = dreams.resume(dream["id"])
    assert nxt["inputs"][1]["session_ids"] == ids[3:]
    assert nxt["options"]["max_cost_usd"] == 0.025
    nxt = dreams.set_max_cost(nxt["id"], None)
    assert dreams.run(nxt["id"], progress=quiet)["status"] == "completed"


def test_chain_budget_is_shared(home, setup, monkeypatch):
    monkeypatch.setattr(dream_mod, "MAX_SESSIONS", 2)
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    chain = [d["id"] for d in dreams.create_chain(store["id"], ids,
                                                  options=DreamOptions(in_place=True))]
    done = dreams.run_chain(chain, progress=quiet, budget_usd=0.025)
    assert [d["status"] for d in done] == ["completed", "failed", "pending"]
    assert done[0]["options"]["max_cost_usd"] == 0.025
    assert done[1]["options"]["max_cost_usd"] == 0.005
    assert done[1]["error"]["type"] == "cost_limit"


def test_cli_max_cost_options(home, setup, capsys):
    _, _, store, ids = setup
    base = ["--home", str(home.home), "dream"]
    assert main(base + ["create", "--store", store["id"], "--sessions", ids[0],
                        "--max-cost", "1.5"]) == 0
    dream = json.loads(capsys.readouterr().out)
    assert dream["options"]["max_cost_usd"] == 1.5
    Dreams(home).cancel(dream["id"])
    assert main(base + ["resume", dream["id"], "--max-cost", "0.5"]) == 0
    assert json.loads(capsys.readouterr().out)["options"]["max_cost_usd"] == 0.5


def stale_dream(dreams, store_id, session_ids):
    dream = dreams.create(store_id, session_ids, options=DreamOptions(in_place=True))
    dreams._set(dream["id"], status="running", pid=DEAD_PID,
                outputs=[{"type": "memory_store", "memory_store_id": store_id}])
    return dream["id"]


def test_recover_stale_cancels_and_resumes_only_its_store(home, setup):
    stores, _, store, ids = setup
    other = stores.create("Other", "")
    dreams = Dreams(home, runner=FakeRunner())
    mine = stale_dream(dreams, store["id"], ids[:2])
    theirs = stale_dream(dreams, other["id"], ids[2:3])
    recovered = dreams.recover_stale(store["id"], alive=lambda pid: False)
    assert {r["dream"] for r in recovered} == {mine, theirs}
    by_id = {r["dream"]: r for r in recovered}
    assert by_id[theirs]["resumed"] is None and by_id[mine]["resumed"]
    assert dreams.get(mine)["status"] == "canceled"
    resumed = dreams.get(by_id[mine]["resumed"])
    assert resumed["status"] == "pending" and resumed["options"]["resumed_from"] == mine
    assert dreams.recover_stale(store["id"], alive=lambda pid: True) == []


def test_nightly_resumes_a_stale_dream_before_new_sessions(home, setup, capsys, monkeypatch):
    _, _, store, ids = setup
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    stale = stale_dream(Dreams(home), store["id"], ids[:2])
    # the importer finds the stale dream's sessions again (changed) plus new ones
    monkeypatch.setattr(Sessions, "import_source", lambda self, source, **kw: {
        "counts": {"created": len(ids)}, "sessions": list(ids)})
    assert main(["--home", str(home.home), "nightly", "--store", store["id"],
                 "--source", "text"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert [r["dream"] for r in result["recovered"]] == [stale]
    assert result["sessions"] == 3  # the two of the stale dream are not dreamed twice
    assert [d["status"] for d in result["dreams"]] == ["completed", "completed"]
    assert result["dreams"][0]["id"] == result["recovered"][0]["resumed"]


def test_nightly_no_recover_and_budget(home, setup, capsys, monkeypatch):
    _, _, store, ids = setup
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    stale = stale_dream(Dreams(home), store["id"], ids[:1])
    monkeypatch.setattr(Sessions, "import_source", lambda self, source, **kw: {
        "counts": {"created": 4}, "sessions": ids[1:]})
    assert main(["--home", str(home.home), "nightly", "--store", store["id"], "--source",
                 "text", "--no-recover", "--max-cost", "0.015"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert "recovered" not in result and Dreams(home).get(stale)["status"] == "running"
    assert result["dreams"][0]["error"]["type"] == "cost_limit"
    state = json.loads((home.home / f"nightly-{store['slug']}.json").read_text())
    assert state["last_run"].startswith(result["since"][:16])  # the window stays open


def test_token_age(tmp_path):
    token = tmp_path / "token"
    token.write_text("x")
    now = time.time()
    os.utime(token, (now - 10 * 86400, now - 10 * 86400))
    assert doctor.check_token_age(token, now).status == "ok"
    os.utime(token, (now - 340 * 86400, now - 340 * 86400))
    check = doctor.check_token_age(token, now)
    assert check.status == "warn" and "claude setup-token" in check.fix
    os.utime(token, (now - 400 * 86400, now - 400 * 86400))
    assert doctor.check_token_age(token, now).status == "fail"


def test_detach_runs_in_its_own_session(home, setup, capsys, monkeypatch):
    _, _, store, ids = setup
    started = []
    monkeypatch.setattr(cli.subprocess, "Popen",
                        lambda cmd, **kw: started.append((cmd, kw)))
    assert main(["--home", str(home.home), "dream", "create", "--store", store["id"],
                 "--sessions", ids[0], "--detach"]) == 0
    assert started[0][1]["start_new_session"] is True
    assert "own session" in cli.DETACH_HELP


def test_stale_dream_without_organizer_pass_and_nothing_left_is_not_resumed(home, setup):
    """An inbox correction dream (final_organize=False) killed after its only analyzer group
    must not come back as a whole-store organizer pass."""
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    dream = dreams.create(store["id"], ids[:1],
                          options=DreamOptions(in_place=True, final_organize=False))
    dreams._set(dream["id"], status="running", pid=DEAD_PID,
                outputs=[{"type": "memory_store", "memory_store_id": store["id"]}],
                report={"groups": [{"group": 1, "inputs": 1, "pages_changed": 1}]})
    recovered = dreams.recover_stale(store["id"], alive=lambda pid: False)
    assert recovered == [{"dream": dream["id"], "store": store["id"], "resumed": None}]
    assert dreams.get(dream["id"])["status"] == "canceled"
    assert len(dreams.list()) == 1  # no organize-only dream was created
    try:
        dreams.resume(dream["id"])
    except ValueError as exc:
        assert "nothing left" in str(exc)
    else:
        raise AssertionError("resume created an organize-only dream")
