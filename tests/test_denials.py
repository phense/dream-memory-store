"""Permission denials: every path an agent is told about lies inside its allowed directories,
and refused tool calls are named in the dream report."""

import re
from pathlib import Path

from dream_memory_store.config import paths
from dream_memory_store.dream import MAX_REPORTED_DENIALS, DreamOptions, Dreams
from dream_memory_store.runner import AgentResult, _abs_rule
from dream_memory_store.sessions import Sessions
from dream_memory_store.store import Stores

from test_dream import FakeRunner


class DenyingRunner(FakeRunner):
    """Like FakeRunner, and each agent reports one refused call outside the store."""

    def __call__(self, **kw):
        res = super().__call__(**kw)
        res.denials = [{"tool": "Write", "input": "{'file_path': '/elsewhere/x.md'}"}]
        return res


def make(home, tmp_path, n=3):
    stores, sessions = Stores(home), Sessions(home)
    store = stores.create("wiki")
    ids = []
    for i in range(n):
        f = tmp_path / f"note{i}.md"
        f.write_text(f"fact {i}")
        ids += sessions.import_source("text", [str(f)])["sessions"]
    return stores, store, ids


def under(path: str, directory) -> bool:
    return Path(path) == Path(directory) or Path(directory) in Path(path).parents


def test_task_message_paths_lie_inside_the_allowed_dirs(tmp_path, monkeypatch):
    # a relative home behind a symlink: the paths an agent is given must still match the
    # path-scoped allow rules, which use the resolved directories
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.chdir(tmp_path)
    home = paths(Path("link") / "dms")
    stores, store, ids = make(home, tmp_path)
    runner = FakeRunner()
    done = Dreams(home, runner=runner).run(
        Dreams(home, runner=runner).create(store["id"], ids, options=DreamOptions(
            in_place=True))["id"], progress=lambda m: None)
    assert done["status"] == "completed", done["error"]
    for call in runner.calls:
        allowed = [Path(d).resolve() for d in [*call["write"], *call["read"]]]
        assert all(Path(d).is_absolute() and Path(d) == Path(d).resolve()
                   for d in [*call["write"], *call["read"]])
        for mentioned in re.findall(r"(?:^|(?<=\s))(/[^\s'\"()]+)", call["message"], re.M):
            mentioned = mentioned.rstrip(".,;:/")
            assert any(under(mentioned, d) for d in allowed), mentioned
        assert str(call["write"][0]) in call["system"]
        assert "/link/" not in call["message"]  # never the symlinked spelling
    assert home.home == (tmp_path / "real" / "dms").resolve()
    assert stores.repo(stores.get(store["id"])).head()  # git works with a relative --home


def test_allow_rules_are_absolute_and_scoped(tmp_path):
    rule = _abs_rule("Write", tmp_path / "x" / ".." / "store")
    assert rule == f"Write(/{(tmp_path / 'store').resolve().as_posix()}/**)"
    assert rule.startswith("Write(//") and rule.endswith("/**)")


def test_report_names_refused_calls(home, tmp_path, monkeypatch):
    stores, store, ids = make(home, tmp_path)
    dreams = Dreams(home, runner=DenyingRunner())
    done = dreams.run(dreams.create(store["id"], ids, options=DreamOptions(
        in_place=True))["id"], progress=lambda m: None)
    assert done["usage"]["permission_denials"] == 4  # 3 analyzers + the organizer
    denials = done["report"]["denials"]
    assert len(denials) == 4
    assert {d["agent"] for d in denials} == {*(f"analyzer-{n:03d}-{sid}"
                                               for n, sid in enumerate(ids, 1)),
                                             "organizer-final"}
    assert denials[0]["tool"] == "Write" and "/elsewhere/x.md" in denials[0]["input"]
    monkeypatch.setattr("dream_memory_store.dream.MAX_REPORTED_DENIALS", 2)
    done = dreams.run(dreams.create(store["id"], ids, options=DreamOptions(
        in_place=True))["id"], progress=lambda m: None)
    assert len(done["report"]["denials"]) == 2
    assert done["usage"]["permission_denials"] == 4  # the count is never capped
    assert MAX_REPORTED_DENIALS == 100


def test_no_denials_gives_an_empty_list(home, tmp_path):
    stores, store, ids = make(home, tmp_path, n=1)
    dreams = Dreams(home, runner=FakeRunner())
    done = dreams.run(dreams.create(store["id"], ids)["id"], progress=lambda m: None)
    assert done["report"]["denials"] == [] and done["usage"]["permission_denials"] == 0
    assert isinstance(AgentResult(True, "").denials, list)
