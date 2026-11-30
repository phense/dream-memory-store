"""dms eval with a fake answering agent and judge: no model calls."""

import json
from pathlib import Path

import pytest

from dream_memory_store import cli
from dream_memory_store.evaluate import JUDGE_SYSTEM, EvalOptions, Evaluator, evaluate_file
from dream_memory_store.store import NotFound, Stores

QUESTIONS = [
    {"id": "q1", "domain": "ops", "question": "How do we deploy?",
     "facts": ["make release", "after review"]},
    {"id": "q2", "domain": "ops", "question": "Which database?", "facts": ["PostgreSQL 16"]},
]


class FakeAgent:
    """Answers from the files under the mounted directories; the judge counts facts found."""

    def __init__(self, fail_ids=()):
        self.calls = []
        self.fail_ids = set(fail_ids)

    def __call__(self, system, message, model, extra, cwd):
        self.calls.append({"system": system, "message": message, "extra": extra, "cwd": cwd})
        if system == JUDGE_SYSTEM:
            facts = [line[2:] for line in message.split("Answer:")[0].splitlines()
                     if line.startswith("- ")]
            answer = message.split("Answer:\n", 1)[1]
            present = sum(f in answer for f in facts)
            return {"ok": True, "answer": json.dumps({"facts_present": present,
                                                      "facts_total": len(facts),
                                                      "contradictions": 0, "missing": []})}
        if any(q in message for q in self.fail_ids):
            return {"ok": False, "answer": "", "error": "boom", "seconds": 1}
        if "mcp__agentic-rag-ro__memory_search" in extra:
            return {"ok": True, "answer": "not found", "cost_usd": 0.02, "turns": 2,
                    "input_tokens": 500, "seconds": 2}
        dirs = [Path(extra[i + 1]) for i, a in enumerate(extra) if a == "--add-dir"]
        text = " ".join(p.read_text() for d in dirs for p in d.rglob("*.md"))
        return {"ok": True, "answer": text, "cost_usd": 0.01, "turns": 3,
                "input_tokens": 1000, "seconds": 1}


@pytest.fixture
def stores(home):
    stores = Stores(home)
    ops = stores.create("ops")
    stores.create_memory(ops["id"], "/deploy.md", "Deploy with make release.", actor="cli")
    return stores


def write_questions(tmp_path, questions=QUESTIONS):
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(questions))
    return path


def test_eval_scores_answers_and_appends_history(home, stores, tmp_path):
    agent = FakeAgent()
    result = evaluate_file(home, stores, str(write_questions(tmp_path)), EvalOptions(),
                           runner=agent, progress=lambda m: None)
    summary = result["summary"]["dms"]
    assert summary["answers"] == 2
    assert summary["mean_score"] == 0.25  # q1: 1 of 2 facts, q2: 0 of 1
    data = json.loads(Path(result["out"]).read_text())
    assert Path(result["out"]).parent == home.home / "eval"
    assert [r["id"] for r in data["results"]] == ["q1", "q2"]
    lines = (home.home / "eval" / "history.jsonl").read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    ops = stores.get("ops")
    assert entry["stores"] == [{"slug": "ops", "head": stores.repo(ops).head(),
                                "memory_count": 1}]
    assert entry["summary"]["dms"]["mean_score"] == 0.25
    assert entry["questions"] == "questions.json" and entry["question_count"] == 2
    # dms answers see only the store directories, read-only file tools
    answer_call = next(c for c in agent.calls if c["system"] != JUDGE_SYSTEM)
    assert "Read,Glob,Grep" in answer_call["extra"]
    assert answer_call["cwd"] == Path(ops["mount_path"])


def test_general_store_is_mounted_and_store_map_applies(home, stores, tmp_path):
    general = stores.create("general")
    stores.create_memory(general["id"], "/db.md", "We use PostgreSQL 16.", actor="cli")
    stores.create("ops-wiki")
    questions = [{**q, "domain": "operations"} for q in QUESTIONS]
    opts = EvalOptions(store_map={"operations": "ops"})
    result = evaluate_file(home, stores, str(write_questions(tmp_path, questions)), opts,
                           runner=FakeAgent(), progress=lambda m: None)
    assert result["summary"]["dms"]["mean_score"] == 0.75
    slugs = [s["slug"] for s in json.loads(
        (home.home / "eval" / "history.jsonl").read_text())["stores"]]
    assert slugs == ["ops", "general"]


def test_unknown_domain_fails_before_any_agent_runs(home, stores, tmp_path):
    agent = FakeAgent()
    questions = [{**QUESTIONS[0], "domain": "nowhere"}]
    with pytest.raises(NotFound):
        evaluate_file(home, stores, str(write_questions(tmp_path, questions)), EvalOptions(),
                      runner=agent, progress=lambda m: None)
    assert agent.calls == []
    # with a default store (as dms nightly passes) the domain falls back to it
    result = evaluate_file(home, stores, str(write_questions(tmp_path, questions)),
                           EvalOptions(default_store="ops"), runner=agent,
                           progress=lambda m: None)
    assert result["summary"]["dms"]["answers"] == 1


def test_rag_system_and_resume(home, stores, tmp_path):
    agent = FakeAgent(fail_ids={"Which database?"})
    opts = EvalOptions(systems=["dms", "rag"], runs=2)
    first = evaluate_file(home, stores, str(write_questions(tmp_path)), opts, runner=agent,
                          progress=lambda m: None, out_file=str(tmp_path / "r1.json"))
    assert first["summary"]["rag"]["not_found"] == 2  # q2 failed, q1 answered "not found"
    assert first["summary"]["dms"]["answers"] == 4
    rerun = FakeAgent()
    second = evaluate_file(home, stores, str(write_questions(tmp_path)), opts, runner=rerun,
                           resume_file=str(tmp_path / "r1.json"), progress=lambda m: None,
                           out_file=str(tmp_path / "r2.json"))
    answers = [c for c in rerun.calls if c["system"] != JUDGE_SYSTEM]
    assert len(answers) == 4  # only the failed q2 answers ran again
    assert all("Which database?" in c["message"] for c in answers)
    assert second["summary"]["rag"]["answers"] == 4


def test_history_shows_trend_per_store(home, stores, tmp_path):
    questions = write_questions(tmp_path)
    evaluate_file(home, stores, str(questions), EvalOptions(), runner=FakeAgent(),
                  progress=lambda m: None)
    ops = stores.get("ops")
    mem = stores.retrieve("ops", path="/deploy.md")
    stores.update_memory(ops["id"], mem["id"], content="Deploy with make release after review."
                         " PostgreSQL 16.", actor="cli")
    evaluate_file(home, stores, str(questions), EvalOptions(), runner=FakeAgent(),
                  progress=lambda m: None)
    rows = Evaluator(home, stores).history("ops")
    assert [r["scores"]["dms"] for r in rows] == [0.25, 1.0]
    assert rows[0]["change"] == {} and rows[1]["change"] == {"dms": 0.75}
    assert rows[0]["stores"][0]["head"] != rows[1]["stores"][0]["head"]
    assert Evaluator(home, stores).history("other") == []


def test_cli_eval_and_history(home, stores, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "eval_runner", FakeAgent())
    questions = write_questions(tmp_path)
    assert cli.main(["--home", str(home.home), "eval", "--questions", str(questions),
                     "--out", str(tmp_path / "out.json")]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["dms"]["mean_score"] == 0.25
    assert cli.main(["--home", str(home.home), "eval", "history", "--store", "ops"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1
    assert cli.main(["--home", str(home.home), "eval"]) == 2
    assert cli.main(["--home", str(home.home), "eval", "--questions", str(questions),
                     "--systems", "dms,web"]) == 2


def test_nightly_runs_eval_after_completed_night(home, stores, tmp_path, capsys, monkeypatch):
    from test_dream import FakeRunner
    from dream_memory_store.dream import Dreams

    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "a.md").write_text("We deploy with make release after review.")
    monkeypatch.setattr(cli, "eval_runner", FakeAgent())
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    questions = write_questions(tmp_path, [{**q, "domain": "anything"} for q in QUESTIONS])

    def fake_import(self, source, refs=None, since=None, project=None, limits=None,
                    exclude=None):
        return orig(self, "text", [str(notes)])
    from dream_memory_store.sessions import Sessions
    orig = Sessions.import_source
    monkeypatch.setattr(Sessions, "import_source", fake_import)
    code = cli.main(["--home", str(home.home), "nightly", "--store", "ops", "--source", "text",
                     "--eval-questions", str(questions)])
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["sessions"] == 1
    assert "dms" in result["eval"]["summary"]
    entry = json.loads((home.home / "eval" / "history.jsonl").read_text())
    assert entry["stores"][0]["slug"] == "ops"
