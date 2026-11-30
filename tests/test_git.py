"""Git history per store: automatic commits, redaction, clone, backfill, dream tags."""

import json
from pathlib import Path

from dream_memory_store.dream import DreamOptions, Dreams
from dream_memory_store.mount import Mount, claude_commit
from dream_memory_store.sessions import Sessions
from dream_memory_store.store import Stores

from test_dream import FakeRunner


def git(stores, store, *args) -> str:
    return stores.repo(stores.get(store)).git(*args).stdout.decode()


def all_objects_text(stores, store) -> str:
    repo = stores.repo(stores.get(store))
    listing = repo.git("rev-list", "--all", "--objects").stdout.decode().split()
    shas = {line for line in listing if len(line) == 40}
    out = []
    for sha in shas:
        out.append(repo.git("cat-file", "-p", sha).stdout.decode("utf-8", "replace"))
    return "\n".join(out)


def test_api_writes_commit_with_actor(home):
    stores = Stores(home)
    s = stores.create("prefs")
    mem = stores.create_memory(s["id"], "/a.md", "one", actor="cli")
    stores.update_memory(s["id"], mem["id"], content="two", actor="cli")
    stores.update_memory(s["id"], mem["id"], path="/b.md", actor="cli")
    stores.delete_memory(s["id"], mem["id"], actor="cli")
    log = stores.git_log(s["id"])
    assert [e["subject"] for e in log] == [
        "cli: delete /b.md", "cli: move /a.md -> /b.md", "cli: update /a.md", "cli: create /a.md"]
    assert {e["actor"] for e in log} == {"cli"}
    # the repository lives outside the mount: agents never see .git
    assert not (Path(s["mount_path"]) / ".git").exists()
    assert ".git" not in {p.name for p in Path(s["mount_path"]).rglob("*")}


def test_sync_is_one_commit_with_message_and_nothing_when_unchanged(home):
    stores = Stores(home)
    s = stores.create("wiki")
    mount = Path(s["mount_path"])
    (mount / "x.md").write_text("x")
    (mount / "y.md").write_text("y")
    stores.sync(s["id"], actor="drm_1:analyzers:group1", message="n001.txt: learned x and y")
    before = len(stores.git_log(s["id"]))
    stores.sync(s["id"], actor="drm_1:organizer:final")
    assert len(stores.git_log(s["id"])) == before
    head = git(stores, s["id"], "log", "-1", "--format=%an%n%B")
    assert head.startswith("drm_1:analyzers:group1\ndrm_1:analyzers:group1: 2 new")
    assert "n001.txt: learned x and y" in head and "+ /x.md" in head


def test_redaction_removes_text_from_git(home):
    stores = Stores(home)
    s = stores.create("secrets")
    mem = stores.create_memory(s["id"], "/k.md", "password hunter2-SECRET")
    stores.update_memory(s["id"], mem["id"], content="password moved to env/app.env")
    assert "hunter2-SECRET" in all_objects_text(stores, s["id"])
    old = [v for v in stores.list_versions(s["id"], mem["id"]) if v["operation"] == "created"][0]
    stores.redact_version(s["id"], old["id"])
    text = all_objects_text(stores, s["id"])
    assert "hunter2-SECRET" not in text
    assert f"[redacted {old['id']}" in text
    assert git(stores, s["id"], "status", "--porcelain") == ""
    assert [e["subject"] for e in stores.git_log(s["id"])][:2] == [
        "api: update /k.md", "api: create /k.md"]


def test_clone_keeps_history(home):
    stores = Stores(home)
    s = stores.create("source")
    stores.create_memory(s["id"], "/a.md", "a")
    c = stores.clone(s["id"], "copy")
    assert [e["subject"] for e in stores.git_log(c["id"])] == ["api: create /a.md"]
    stores.create_memory(c["id"], "/b.md", "b")
    assert len(stores.git_log(c["id"])) == 2 and len(stores.git_log(s["id"])) == 1


def test_rebuild_backfills_stores_without_history(home):
    stores = Stores(home)
    s = stores.create("legacy")
    mount = Path(s["mount_path"])
    (mount / "a.md").write_text("a")
    stores.sync(s["id"], actor="old-run")
    (mount / "a.md").rename(mount / "b.md")
    stores.sync(s["id"], actor="old-run-2")
    # simulate a database written before git history existed
    stores.db.execute("update versions set change_id=NULL")
    stores.db.execute("delete from changes")
    stores.repo(s).remove()
    result = stores.rebuild_git(s["id"])
    assert result["commits"] == 2
    subjects = [e["subject"] for e in stores.git_log(s["id"])]
    assert subjects == ["old-run-2: 1 moved", "old-run: 1 new"]
    assert git(stores, s["id"], "ls-files").split() == ["b.md"]
    assert git(stores, s["id"], "status", "--porcelain") == ""


def test_dream_commits_each_step_and_tags_the_result(home, tmp_path):
    stores, sessions = Stores(home), Sessions(home)
    store = stores.create("Project Memory")
    ids = []
    for i in range(4):
        f = tmp_path / f"n{i}.md"
        f.write_text(f"session {i} fact")
        ids += sessions.import_source("text", [str(f)])["sessions"]
    dreams = Dreams(home, runner=FakeRunner())
    dream = dreams.create(store["id"], ids,
                          options=DreamOptions(group_size=2, parallel=2, in_place=True))
    done = dreams.run(dream["id"], progress=lambda m: None)
    assert done["status"] == "completed", done["error"]
    log = stores.git_log(store["id"], limit=50)
    actors = [e["actor"] for e in log]
    assert f"{dream['id']}:analyzers:group1" in actors
    assert f"{dream['id']}:analyzers:group2" in actors
    assert f"{dream['id']}:organizer:final" in actors
    assert f"tag: dream/{dream['id']}" in log[0]["refs"]
    body = git(stores, store["id"], "log", "--format=%B",
               f"--author={dream['id']}:analyzers:group1")
    assert ": ok" in body  # the analyzers' own summaries
    assert git(stores, store["id"], "status", "--porcelain") == ""


def test_session_hook_commits_only_writable_stores(home):
    stores = Stores(home)
    rw, ro = stores.create("notes"), stores.create("shared")
    (Path(rw["mount_path"]) / "n.md").write_text("n")
    (Path(ro["mount_path"]) / "r.md").write_text("r")
    out = claude_commit(stores, [Mount("notes", "read_write"), Mount("shared", "read_only")],
                        json.dumps({"session_id": "abc", "hook_event_name": "Stop"}))
    assert json.loads(out) == {"suppressOutput": True}
    assert stores.git_log(rw["id"])[0]["actor"] == "session:abc"
    assert stores.git_log(ro["id"]) == []


def test_git_failure_never_breaks_a_write(home, monkeypatch):
    stores = Stores(home)
    s = stores.create("robust")
    monkeypatch.setenv("PATH", "/nonexistent")
    mem = stores.create_memory(s["id"], "/a.md", "a")
    assert mem["content"] == "a"
    monkeypatch.undo()
    stores.create_memory(s["id"], "/b.md", "b")
    assert set(git(stores, s["id"], "ls-files").split()) == {"a.md", "b.md"}


def test_repository_has_no_absolute_worktree_and_can_be_served(home, tmp_path):
    import subprocess
    stores = Stores(home)
    s = stores.create("portable")
    stores.create_memory(s["id"], "/a.md", "a")
    repo = stores.repo(stores.get(s["id"]))
    assert "worktree" not in (repo.git_dir / "config").read_text()
    # an older repository with a path from another machine heals on the next write
    repo.git("config", "core.worktree", "/nonexistent/elsewhere")
    stores.create_memory(s["id"], "/b.md", "b")
    assert "worktree" not in (repo.git_dir / "config").read_text()
    # --no-local forces upload-pack/pack-objects, as a fetch over SSH does
    proc = subprocess.run(["git", "clone", "-q", "--mirror", "--no-local", str(repo.git_dir),
                           str(tmp_path / "mirror.git")], capture_output=True)
    assert proc.returncode == 0, proc.stderr
