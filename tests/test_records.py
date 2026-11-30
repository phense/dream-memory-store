"""Restore points of in-place dreams, input cleanup and pruning of dream records."""

import json
from pathlib import Path

import dream_memory_store.dream as dream_mod
from dream_memory_store.cli import main
from dream_memory_store.dream import DreamOptions, Dreams

from test_dream import FakeRunner, setup  # noqa: F401  (fixture)


def files(mount) -> dict[str, str]:
    mount = Path(mount)
    return {p.relative_to(mount).as_posix(): p.read_text() for p in sorted(mount.rglob("*"))
            if p.is_file()}


def git(stores, store, *args) -> str:
    return stores.repo(stores.get(store)).git(*args).stdout.decode().strip()


def test_in_place_dream_tags_its_starting_point(home, setup):
    stores, _, store, ids = setup
    mount = Path(store["mount_path"])
    (mount / "unsynced.md").write_text("edited by hand")  # recorded before the tag
    before = files(mount)
    dreams = Dreams(home, runner=FakeRunner())
    done = dreams.run(dreams.create(store["id"], ids[:2], options=DreamOptions(in_place=True))
                      ["id"], progress=lambda m: None)
    assert done["status"] == "completed", done["error"]
    point = done["report"]["restore_point"]
    assert point["type"] == "git_tag" and point["tag"] == f"pre-dream/{done['id']}"
    assert git(stores, store["id"], "rev-parse", f"{point['tag']}^{{commit}}") == point["commit"]
    tagged = set(git(stores, store["id"], "ls-tree", "-r", "--name-only", point["tag"]).split())
    assert tagged == set(before)
    actors = [e["actor"] for e in stores.git_log(store["id"], 50)]
    assert "external" in actors
    records = home.records / done["id"]
    assert not (records / "store-before").exists()
    assert not (records / "inputs").exists()  # copies of the transcripts are gone
    assert (records / "report.json").exists() and (records / "logs").is_dir()


def test_rollback_to_pre_dream_tag_through_the_cli(home, setup):
    stores, _, store, ids = setup
    stores.protect(store["id"], writable=False)
    before = files(store["mount_path"])
    dreams = Dreams(home, runner=FakeRunner())
    done = dreams.run(dreams.create(store["id"], ids, options=DreamOptions(in_place=True))["id"],
                      progress=lambda m: None)
    assert files(store["mount_path"]) != before
    base = ["--home", str(home.home)]
    assert main(base + ["store", "protect", store["id"], "--writable"]) == 0
    assert main(base + ["git", store["id"], "restore", f"--source=pre-dream/{done['id']}",
                        "--staged", "--worktree", "--", "."]) == 0
    assert main(base + ["store", "sync", store["id"], "--actor", "rollback"]) == 0
    assert main(base + ["store", "protect", store["id"]]) == 0
    assert files(store["mount_path"]) == before
    assert {m["path"].lstrip("/") for m in stores.list_memories(store["id"])} == set(before)
    assert stores.git_log(store["id"], 1)[0]["actor"] == "rollback"
    assert git(stores, store["id"], "status", "--short") == ""
    assert git(stores, store["id"], "diff", "--stat", f"pre-dream/{done['id']}", "HEAD") == ""


def test_snapshot_fallback_without_git_or_without_a_commit(home, setup, monkeypatch):
    stores, _, store, ids = setup
    monkeypatch.setattr(dream_mod, "git_available", lambda: False)
    dreams = Dreams(home, runner=FakeRunner())
    done = dreams.run(dreams.create(store["id"], ids[:1], options=DreamOptions(in_place=True))
                      ["id"], progress=lambda m: None)
    assert done["report"]["restore_point"]["type"] == "snapshot"
    assert (home.records / done["id"] / "store-before" / "existing.md").read_text() == "kept"
    monkeypatch.undo()
    empty = stores.create("empty")  # a repository without a first commit
    done = dreams.run(dreams.create(empty["id"], ids[:1], options=DreamOptions(in_place=True))
                      ["id"], progress=lambda m: None)
    assert done["status"] == "completed", done["error"]
    assert done["report"]["restore_point"]["type"] == "snapshot"


def test_keep_inputs(home, setup):
    _, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner(fail_on="002-"))
    done = dreams.run(dreams.create(store["id"], ids[:2], options=DreamOptions(keep_inputs=True))
                      ["id"], progress=lambda m: None)
    assert done["status"] == "failed"
    assert len(list((home.records / done["id"] / "inputs").iterdir())) == 2


def test_rebuild_recreates_pre_dream_tags(home, setup):
    stores, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    first = dreams.run(dreams.create(store["id"], ids[:2], options=DreamOptions(in_place=True))
                       ["id"], progress=lambda m: None)
    second = dreams.run(dreams.create(store["id"], ids[2:4], options=DreamOptions(in_place=True))
                        ["id"], progress=lambda m: None)
    trees = {d["id"]: git(stores, store["id"], "rev-parse", f"pre-dream/{d['id']}^{{tree}}")
             for d in (first, second)}
    stores.rebuild_git(store["id"])
    for dream_id, tree in trees.items():
        assert git(stores, store["id"], "rev-parse", f"pre-dream/{dream_id}^{{tree}}") == tree


def test_prune_records(home, setup, capsys):
    stores, _, store, ids = setup
    dreams = Dreams(home, runner=FakeRunner())
    keep = DreamOptions(in_place=True, keep_inputs=True)
    old = dreams.run(dreams.create(store["id"], ids[:1], options=keep)["id"],
                     progress=lambda m: None)
    (home.records / old["id"] / "store-before").mkdir()  # as an older version left it
    (home.records / old["id"] / "store-before" / "a.md").write_text("snapshot")
    recent = dreams.run(dreams.create(store["id"], ids[1:2], options=keep)["id"],
                        progress=lambda m: None)
    pending = dreams.create(store["id"], ids[2:3])
    (home.records / pending["id"] / "inputs").mkdir(parents=True)
    dreams.db.execute("update dreams set ended_at='2026-01-01T00:00:00Z' where id=?",
                      (old["id"],))
    dreams.db.execute("update dreams set created_at='2026-01-01T00:00:00Z' where id=?",
                      (pending["id"],))

    dry = dreams.prune_records(30, dry_run=True)
    assert {(r["dream"], Path(r["path"]).name) for r in dry["removed"]} == {
        (old["id"], "store-before"), (old["id"], "inputs")}
    assert dry["bytes"] > 0 and (home.records / old["id"] / "inputs").exists()

    assert main(["--home", str(home.home), "dream", "prune-records"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["bytes"] == dry["bytes"] and not result["dry_run"]
    gone = home.records / old["id"]
    assert not (gone / "inputs").exists() and not (gone / "store-before").exists()
    assert (gone / "report.json").exists() and (gone / "logs").exists()
    assert (home.records / recent["id"] / "inputs").exists()
    assert (home.records / pending["id"] / "inputs").exists()
