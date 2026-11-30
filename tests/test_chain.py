"""More than 100 sessions: chains of dreams."""

import json

import pytest

import dream_memory_store.cli as cli
import dream_memory_store.dream as dream_mod
from dream_memory_store.cli import main
from dream_memory_store.dream import DreamOptions, Dreams
from dream_memory_store.sessions import Sessions

from test_dream import FakeRunner, setup  # noqa: F401  (fixture)


def quiet(m):
    pass


@pytest.fixture
def small_batches(monkeypatch):
    monkeypatch.setattr(dream_mod, "MAX_SESSIONS", 2)


def test_chain_continues_in_the_first_dreams_output_store(home, setup, small_batches):
    stores, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    chain = dreams.create_chain(store["id"], ids, options=DreamOptions(group_size=1))
    assert [len(d["inputs"][1]["session_ids"]) for d in chain] == [2, 2, 1]
    first = chain[0]
    assert not first["options"]["in_place"] and first["options"]["chain_into"] is None
    for later in chain[1:]:
        assert later["options"]["in_place"] and later["options"]["chain_into"] == first["id"]
        assert later["options"]["group_size"] == 1
    done = dreams.run_chain([d["id"] for d in chain], progress=quiet)
    assert [d["status"] for d in done] == ["completed"] * 3
    out = done[0]["outputs"][0]["memory_store_id"]
    assert out != store["id"]
    assert {d["outputs"][0]["memory_store_id"] for d in done} == {out}
    assert done[1]["inputs"][0]["memory_store_id"] == out  # what it actually read
    assert dreams.analyzed_sessions(out) == set(ids)
    assert [m["path"] for m in stores.list_memories(store["id"])] == ["/existing.md"]


def test_in_place_chain(home, setup, small_batches):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    chain = dreams.create_chain(store["id"], ids, options=DreamOptions(in_place=True))
    assert all(d["options"]["in_place"] and not d["options"]["chain_into"] for d in chain)
    done = dreams.run_chain([d["id"] for d in chain], progress=quiet)
    assert {d["outputs"][0]["memory_store_id"] for d in done} == {store["id"]}
    assert dreams.analyzed_sessions(store["id"]) == set(ids)


def test_chain_stops_at_failure_and_continues_after_resume(home, setup, small_batches):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner(fail_on=ids[2]))
    chain = [d["id"] for d in dreams.create_chain(store["id"], ids)]
    done = dreams.run_chain(chain, progress=quiet)
    assert [d["status"] for d in done] == ["completed", "failed", "pending"]
    hint = cli.chain_result(done)["next"]
    assert hint == [f"dms dream resume {chain[1]} --wait", f"dms dream run-chain {chain[2]}"]
    dreams.runner = FakeRunner()
    resumed = dreams.resume(chain[1])
    rest = dreams.run_chain([resumed["id"], chain[2]], progress=quiet)
    assert [d["status"] for d in rest] == ["completed", "completed"]
    out = done[0]["outputs"][0]["memory_store_id"]
    assert dreams.analyzed_sessions(out) == set(ids)
    # cancel_rest leaves nothing pending
    dreams.runner = FakeRunner(fail_on="001-")
    again = [d["id"] for d in dreams.create_chain(store["id"], ids)]
    stopped = dreams.run_chain(again, progress=quiet, cancel_rest=True)
    assert [d["status"] for d in stopped] == ["failed", "canceled", "canceled"]


def test_chain_validates_before_creating_anything(home, setup):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    with pytest.raises(KeyError):
        dreams.create_chain(store["id"], ids + ["sesn_missing"])
    with pytest.raises(ValueError):
        dreams.create_chain(store["id"], [])
    assert dreams.list() == []


def test_cli_create_with_more_than_100_sessions(home, setup, tmp_path, capsys):
    _, sessions, store, _ = setup
    notes = tmp_path / "many"
    notes.mkdir()
    for i in range(101):
        (notes / f"m{i:03d}.md").write_text(f"note {i}")
    ids = Sessions(home).import_source("text", [str(notes)])["sessions"]
    id_file = tmp_path / "ids.txt"
    id_file.write_text("\n".join(ids))
    assert main(["--home", str(home.home), "dream", "create", "--store", store["id"],
                 "--sessions-file", str(id_file)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert [len(d["inputs"][1]["session_ids"]) for d in result["dreams"]] == [100, 1]
    assert result["run"] == "dms dream run-chain " + " ".join(d["id"] for d in result["dreams"])
    assert all(d["status"] == "pending" for d in result["dreams"])


def test_cli_wait_and_run_chain(home, setup, small_batches, capsys, monkeypatch):
    _, _, store, ids = setup
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner(
        fail_on=ids[4])))
    base = ["--home", str(home.home), "dream"]
    assert main(base + ["create", "--store", store["id"], "--sessions", ",".join(ids),
                        "--in-place", "--wait"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert [d["status"] for d in result["dreams"]] == ["completed", "completed", "failed"]
    assert result["next"] == [f"dms dream resume {result['dreams'][2]['id']} --wait"]
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    assert main(base + ["create", "--store", store["id"], "--sessions", ",".join(ids)]) == 0
    chain = [d["id"] for d in json.loads(capsys.readouterr().out)["dreams"]]
    assert main(base + ["run-chain", *chain]) == 0
    done = json.loads(capsys.readouterr().out)
    assert [d["status"] for d in done["dreams"]] == ["completed"] * 3 and "next" not in done


def test_nightly_uses_a_chain(home, setup, small_batches, capsys, monkeypatch):
    _, _, store, ids = setup
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    monkeypatch.setattr(Sessions, "import_source", lambda self, source, **kw: {
        "counts": {"created": len(ids)}, "sessions": list(ids)})
    assert main(["--home", str(home.home), "nightly", "--store", store["id"],
                 "--source", "text"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["sessions"] == 5 and [d["status"] for d in result["dreams"]] == \
        ["completed"] * 3
    assert (home.home / f"nightly-{store['slug']}.json").exists()


def test_nightly_takes_several_projects_once_each(home, setup, small_batches, capsys,
                                                 monkeypatch):
    _, _, store, ids = setup
    calls = []
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))

    def fake_import(self, source, project=None, **kw):
        calls.append(project)
        found = ids[:3] if project == "app-a" else ids[2:]  # ids[2] matches both
        return {"counts": {"created": len(found)}, "sessions": list(found)}

    monkeypatch.setattr(Sessions, "import_source", fake_import)
    assert main(["--home", str(home.home), "nightly", "--store", store["id"], "--source",
                 "text", "--project", "app-a,app-b", "--project", " "]) == 0
    assert calls == ["app-a", "app-b"]
    assert json.loads(capsys.readouterr().out)["sessions"] == 5


def test_cli_detach_starts_one_process_for_the_chain(home, setup, small_batches, capsys,
                                                     monkeypatch):
    _, _, store, ids = setup
    started = []
    monkeypatch.setattr(cli.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    assert main(["--home", str(home.home), "dream", "create", "--store", store["id"],
                 "--sessions", ",".join(ids), "--detach"]) == 0
    result = json.loads(capsys.readouterr().out)
    chain = [d["id"] for d in result["dreams"]]
    assert len(started) == 1 and started[0][-4:] == ["run-chain", *chain]
    assert result["log"].endswith(f"records/{chain[0]}.log")
