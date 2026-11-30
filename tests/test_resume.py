"""Resuming failed or canceled dreams, and which sessions count as analyzed."""

import importlib.util
import json
from pathlib import Path

import pytest

from dream_memory_store.cli import main
from dream_memory_store.dream import DreamOptions, Dreams
from dream_memory_store.runner import AgentResult

from test_dream import FakeRunner, setup  # noqa: F401  (fixture)


def quiet(m):
    pass


def failing_organizer(inner):
    def runner(**kw):
        if "Your assigned transcript file" not in kw["message"]:
            return AgentResult(False, "", error="organizer crashed")
        return inner(**kw)
    return runner


def test_analyzed_sessions_counts_finished_groups_minus_failures(home, setup):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner(fail_on="003-"))
    failed = dreams.run(dreams.create(store["id"], ids, options=DreamOptions(group_size=2))["id"],
                        progress=quiet)
    out = failed["outputs"][0]["memory_store_id"]
    assert dreams.analyzed_sessions(out) == set(ids) - {ids[2]}
    assert dreams.analyzed_sessions(store["id"]) == set()  # it never wrote the input store
    # a canceled dream counts only the groups it finished, in input order
    canceled = dreams.create(store["id"], ids, options=DreamOptions(in_place=True))
    dreams._set(canceled["id"], status="canceled",
                outputs=[{"type": "memory_store", "memory_store_id": store["id"]}],
                report={"groups": [{"group": 1, "inputs": 2}],
                        "failures": [{"input": f"002-{ids[1]}.txt", "reason": "boom"}]})
    assert dreams.analyzed_sessions(store["slug"]) == {ids[0]}


def test_resume_failed_dream_writes_into_its_output_store(home, setup):
    stores, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner(fail_on="003-"))
    failed = dreams.run(dreams.create(store["id"], ids, instructions="focus",
                                      options=DreamOptions(group_size=2, parallel=1))["id"],
                        progress=quiet)
    out = failed["outputs"][0]["memory_store_id"]
    dreams.runner = FakeRunner()
    resumed = dreams.resume(failed["id"])
    assert resumed["status"] == "pending"
    assert resumed["inputs"] == [{"type": "memory_store", "memory_store_id": out},
                                 {"type": "sessions", "session_ids": [ids[2]]}]
    opts = resumed["options"]
    assert opts["resumed_from"] == failed["id"] and opts["in_place"]
    assert (opts["group_size"], opts["parallel"]) == (2, 1)
    assert resumed["instructions"] == "focus"
    done = dreams.run(resumed["id"], progress=quiet)
    assert done["status"] == "completed", done["error"]
    assert done["outputs"][0]["memory_store_id"] == out
    assert dreams.analyzed_sessions(out) == set(ids)
    assert [m["path"] for m in stores.list_memories(store["id"])] == ["/existing.md"]


def test_resume_with_nothing_left_runs_only_the_organizer(home, setup):
    _, _, store, ids = setup
    inner = FakeRunner()
    dreams = Dreams(home, runner=failing_organizer(inner))
    failed = dreams.run(dreams.create(store["id"], ids[:2],
                                      options=DreamOptions(in_place=True))["id"], progress=quiet)
    assert failed["error"]["type"] == "organizer_failed"
    dreams.runner = inner
    resumed = dreams.resume(failed["id"])
    assert resumed["inputs"][1]["session_ids"] == []
    assert resumed["options"]["final_organize"] and resumed["options"]["in_place"]
    calls = len(inner.calls)
    done = dreams.run(resumed["id"], progress=quiet)
    assert done["status"] == "completed", done["error"]
    assert len(inner.calls) == calls + 1  # the organizer only


def test_resume_refuses_other_states(home, setup):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    pending = dreams.create(store["id"], ids[:1])
    with pytest.raises(ValueError, match="only a failed or canceled"):
        dreams.resume(pending["id"])
    done = dreams.run(pending["id"], progress=quiet)
    with pytest.raises(ValueError, match="is completed"):
        dreams.resume(done["id"])
    running = dreams.create(store["id"], ids[:1])
    dreams._set(running["id"], status="running")
    with pytest.raises(ValueError, match="cancel a dream"):
        dreams.resume(running["id"])


def test_resume_cli_exit_codes(home, setup, capsys, monkeypatch):
    _, _, store, ids = setup
    import dream_memory_store.cli as cli
    dreams = Dreams(home, runner=FakeRunner(fail_on="002-"))
    failed = dreams.run(dreams.create(store["id"], ids[:2])["id"], progress=quiet)
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    base = ["--home", str(home.home), "dream", "resume"]
    assert main(base + [failed["id"], "--wait"]) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["status"] == "completed" and done["options"]["resumed_from"] == failed["id"]
    assert main(base + [done["id"]]) == 2  # a completed dream cannot be resumed
    assert "only a failed or canceled" in capsys.readouterr().err


def test_migration_script_uses_analyzed_sessions():
    path = Path(__file__).resolve().parents[1] / "scripts" / "migrate_agentic_rag.py"
    spec = importlib.util.spec_from_file_location("migrate_agentic_rag", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert not hasattr(module, "covered")
    assert "analyzed_sessions" in path.read_text()
