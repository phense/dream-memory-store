"""The dream pipeline with a fake runner: no model calls."""

import re
from pathlib import Path

import pytest

from dream_memory_store.dream import DreamOptions, Dreams
from dream_memory_store.mount import Mount, mount_note
from dream_memory_store.runner import AgentResult
from dream_memory_store.sessions import Sessions
from dream_memory_store.store import Stores


class FakeRunner:
    """Analyzers write one page per transcript; the organizer merges and leaves a stub."""

    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on

    def __call__(self, *, system_prompt, message, cwd, model, write_dirs, read_dirs, **kw):
        self.calls.append({"system": system_prompt, "message": message, "model": model,
                           "write": write_dirs, "read": read_dirs})
        mem = Path(write_dirs[0])
        m = re.search(r"Your assigned transcript file: (\S+)", message)
        if m:
            path = Path(m.group(1))
            if self.fail_on and self.fail_on in path.name:
                return AgentResult(False, "", error="boom")
            text = path.read_text()
            assert path.parent in [Path(d) for d in read_dirs]
            page = mem / f"{path.stem}.md"
            page.write_text(f"---\nname: {path.stem}\n---\n{text[:60]}")
            with open(mem / "_index.md", "a") as idx:
                idx.write(f"[[{path.stem}]] - page\n")
            return AgentResult(True, '{"summary": "ok"}', usage={"input_tokens": 100,
                                                                "output_tokens": 10},
                               cost_usd=0.01, models=["claude-sonnet-5-5"], seconds=1)
        pages = sorted(p for p in mem.glob("*.md") if p.name != "_index.md")
        if len(pages) >= 2:
            pages[0].write_text(pages[0].read_text() + "\nmerged")
            pages[1].write_text(f"MOVED TO [[{pages[0].stem}]]")
        return AgentResult(True, '{"index_entries": 2, "changes": ["merged"]}',
                           usage={"input_tokens": 50}, models=["claude-sonnet-5-5"])


@pytest.fixture
def setup(home, tmp_path):
    stores, sessions = Stores(home), Sessions(home)
    store = stores.create("Project Memory", "what the agents learned")
    stores.create_memory(store["id"], "/existing.md", "kept")
    ids = []
    for i in range(5):
        f = tmp_path / f"n{i}.md"
        f.write_text(f"session {i} fact")
        ids += sessions.import_source("text", [str(f)])["sessions"]
    return stores, sessions, store, ids


def test_dream_writes_new_store_and_leaves_input(home, setup):
    stores, _, store, ids = setup
    runner = FakeRunner()
    dreams = Dreams(home, runner=runner)
    dream = dreams.create(store["id"], ids, options=DreamOptions(group_size=2, parallel=2))
    assert dream["status"] == "pending" and dream["id"].startswith("drm_01")
    done = dreams.run(dream["id"], progress=lambda m: None)
    assert done["status"] == "completed", done["error"]
    out_id = done["outputs"][0]["memory_store_id"]
    assert out_id != store["id"]
    assert [m["path"] for m in stores.list_memories(store["id"])] == ["/existing.md"]
    out_paths = {m["path"] for m in stores.list_memories(out_id)}
    assert "/existing.md" in out_paths and "/_index.md" in out_paths
    assert len(done["report"]["stubs_removed"]) == 1
    assert done["report"]["inputs_processed"] == 5 and done["report"]["organized"]
    assert done["usage"]["agents"] == 6 and done["usage"]["models"] == ["claude-sonnet-5-5"]
    assert not stores.is_protected(out_id)  # as accessible as its source
    # prompts were filled for this machine, not for Managed Agents mounts
    analyzer = runner.calls[0]
    assert "/mnt/session/uploads/" not in analyzer["system"]
    assert str(Path(stores.get(out_id)["mount_path"]).resolve()) in analyzer["system"]
    assert analyzer["model"] == "sonnet"
    actors = {v["actor"].split(":")[1] for v in stores.list_versions(out_id, limit=500)
              if ":" in v["actor"]}
    assert {"clone", "analyzers", "organizer", "stub-sweep"} <= actors


def test_in_place_and_scoped_organizer(home, setup):
    stores, _, store, ids = setup
    runner = FakeRunner()
    dreams = Dreams(home, runner=runner)
    opts = DreamOptions(group_size=2, parallel=1, organize_every=2, in_place=True)
    done = dreams.run(dreams.create(store["id"], ids, options=opts)["id"], progress=lambda m: None)
    assert done["status"] == "completed"
    assert done["outputs"][0]["memory_store_id"] == store["id"]
    labels = [p["label"] for p in done["report"]["organizer_passes"]]
    assert labels[-1] == "final" and any(x.startswith("scoped") for x in labels)
    assert done["report"]["restore_point"]["tag"] == f"pre-dream/{done['id']}"
    assert not (home.records / done["id"] / "store-before").exists()
    assert not (home.records / done["id"] / "inputs").exists()


def test_failed_input_marks_dream_failed(home, setup):
    stores, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner(fail_on="003-"))
    done = dreams.run(dreams.create(store["id"], ids)["id"], progress=lambda m: None)
    assert done["status"] == "failed"
    assert done["error"]["type"] == "inputs_not_processed"
    assert done["outputs"]  # partial output is kept


def test_limits_and_lifecycle(home, setup):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    with pytest.raises(ValueError):
        dreams.create(store["id"], [])
    d = dreams.create(store["id"], ids[:1])
    with pytest.raises(ValueError):
        dreams.archive(d["id"])
    assert dreams.cancel(d["id"])["status"] == "canceled"
    assert dreams.cancel(d["id"])["status"] == "canceled"
    assert dreams.archive(d["id"])["archived_at"]
    assert d["id"] not in [x["id"] for x in dreams.list()]


def test_mount_note_caps_instructions(home, setup):
    stores, _, store, _ = setup
    stores.create_memory(store["id"], "/_pinned.md", "P" * 5000)
    note = mount_note(stores, [Mount(store["id"], preload="/_pinned.md")])
    assert "read-only" in note and "cut at 4,096" in note
    assert note.count("P") <= 4096


def test_in_place_dream_keeps_protection_state(home, setup):
    stores, _, store, ids = setup
    stores.protect(store["id"], writable=False)
    dreams = Dreams(home, runner=FakeRunner())
    dream = dreams.create(store["id"], ids[:2], options=DreamOptions(in_place=True))
    assert dreams.run(dream["id"], progress=lambda m: None)["status"] == "completed"
    assert stores.is_protected(store["id"])


def test_limit_wait_seconds_parses_reset_time():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from dream_memory_store.dream import limit_wait_seconds
    now = datetime(2026, 11, 30, 11, 28, tzinfo=ZoneInfo("Europe/Berlin"))
    msg = "You've hit your 5-hour limit · resets 12:20pm (Europe/Berlin)"
    assert limit_wait_seconds(msg, now) == 52 * 60 + 120
    assert limit_wait_seconds("You've hit your weekly limit", now) == 900.0
    assert limit_wait_seconds("boom", now) is None
    late = datetime(2026, 11, 30, 23, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    assert limit_wait_seconds("hit your limit · resets 1am (Europe/Berlin)", late) == 2 * 3600 + 120


def test_dream_waits_for_usage_limit_and_retries(home, setup, monkeypatch):
    import dream_memory_store.dream as dream_mod
    from dream_memory_store.runner import AgentResult as AR
    stores, _, store, ids = setup
    monkeypatch.setattr(dream_mod, "limit_wait_seconds", lambda error, now=None: 0.01
                        if error and "limit" in error else None)
    inner, hits = FakeRunner(), []

    def runner(**kw):
        if not hits:
            hits.append(1)
            return AR(False, "", error="You've hit your 5-hour limit · resets 12:20pm (UTC)")
        return inner(**kw)

    messages = []
    dreams = Dreams(home, runner=runner)
    dream = dreams.create(store["id"], ids[:2], options=DreamOptions(group_size=1, parallel=1))
    done = dreams.run(dream["id"], progress=messages.append)
    assert done["status"] == "completed", done["error"]
    assert done["report"]["inputs_processed"] == 2
    assert any("usage limit reached" in m for m in messages)


def test_mount_note_names_index_size_and_flags_large_ones(home):
    from dream_memory_store.mount import LARGE_INDEX_BYTES, Mount, index_line, mount_note
    stores = Stores(home)
    small, big = stores.create("small"), stores.create("big")
    stores.create_memory(small["id"], "/_index.md", "## a\n- [[x]] — x\n")
    stores.create_memory(big["id"], "/_index.md",
                         "## a\n" + "- [[p]] — " + "y" * (LARGE_INDEX_BYTES + 10) + "\n")
    assert index_line(small["mount_path"]) == "  Index: _index.md, 1 entries, 1 KB"
    assert "large: grep it" in index_line(big["mount_path"])
    note = mount_note(stores, [Mount("small"), Mount("big")])
    assert note.count("Index: _index.md") == 2 and "Grep it" in note


def test_organize_only_dream_gets_index_budget_note(home, setup):
    from dream_memory_store.dream import INDEX_BUDGET_BYTES
    stores, _, store, _ = setup
    stores.create_memory(store["id"], "/_index.md", "## a\n" + "- [[x]] — " + "z" * (INDEX_BUDGET_BYTES + 5) + "\n")
    runner = FakeRunner()
    dreams = Dreams(home, runner=runner)
    dream = dreams.create(store["id"], [], organize_only=True)
    assert dream["options"]["in_place"] is True
    done = dreams.run(dream["id"], progress=lambda m: None)
    assert done["status"] == "completed", done["error"]
    assert len(runner.calls) == 1 and "give the index levels" in runner.calls[0]["message"]


def test_index_counting_spans_group_indexes(tmp_path):
    (tmp_path / "net").mkdir()
    (tmp_path / "_index.md").write_text("## Groups\n- [[net/_index]] — network\n")
    (tmp_path / "net" / "_index.md").write_text("## net\n- [[vlan]] — v\n- [[dns]] — d\n")
    assert Dreams._count_index(tmp_path) == 2
