"""Sharing a store through a git remote: a local bare repository stands in for the server."""

import json
import subprocess
from pathlib import Path

import pytest

from dream_memory_store import cli
from dream_memory_store.config import paths
from dream_memory_store.store import StoreError, Stores, display_url


@pytest.fixture
def setup(home, tmp_path):
    bare = tmp_path / "hub.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    hub = Stores(home)
    copy = Stores(paths(tmp_path / "copy-home"))
    s = hub.create("team-wiki")
    hub.create_memory(s["id"], "/_index.md", "[[deploy]] - how we deploy\n", actor="cli")
    hub.create_memory(s["id"], "/deploy.md", "Deploy with make release.\n", actor="cli")
    hub.set_remote("team-wiki", str(bare))
    c = copy.create("team-wiki")
    copy.set_remote(c["id"], str(bare))
    return hub, copy, bare


def heads(hub, copy):
    return hub.repo(hub.get("team-wiki")).head(), copy.repo(copy.get("team-wiki")).head()


def test_remote_is_stored_in_metadata_and_git(setup):
    hub, _, bare = setup
    store = hub.get("team-wiki")
    assert store["metadata"]["remote"] == str(bare)
    assert hub.repo(store).remote_url() == str(bare)
    hub.set_remote("team-wiki", None)
    assert "remote" not in hub.get("team-wiki")["metadata"]
    assert hub.repo(store).remote_url() is None
    with pytest.raises(StoreError, match="has no remote"):
        hub.push("team-wiki")


def test_push_then_pull_records_versions_without_a_second_commit(setup):
    hub, copy, bare = setup
    pushed = hub.push("team-wiki")
    assert pushed["head"] == heads(hub, copy)[0]
    result = copy.pull("team-wiki")
    assert result["fast_forward"] and result["before"] is None
    assert sorted(result["synced"]["created"]) == ["/_index.md", "/deploy.md"]
    hub_head, copy_head = heads(hub, copy)
    assert copy_head == hub_head  # no extra local commit
    assert copy.retrieve("team-wiki", path="/deploy.md")["content"] == "Deploy with make release.\n"
    versions = copy.list_versions("team-wiki")
    assert {v["actor"] for v in versions} == {f"pull:{bare}"}
    change = copy.db.execute("select commit_sha from changes order by rowid desc").fetchone()
    assert change["commit_sha"] == copy_head
    assert copy.repo(copy.get("team-wiki")).dirty() == []
    # nothing new: a second pull changes nothing
    again = copy.pull("team-wiki")
    assert not again["fast_forward"] and not any(again["synced"].values())


def test_pull_fast_forwards_new_commits_and_tags_into_a_protected_copy(setup):
    hub, copy, _ = setup
    hub.push("team-wiki")
    copy.pull("team-wiki")
    copy.protect("team-wiki", writable=False)
    mem = hub.retrieve("team-wiki", path="/deploy.md")
    hub.update_memory("team-wiki", mem["id"], content="Deploy with make ship.\n", actor="cli")
    hub.tag("team-wiki", "dream/drm_test")
    hub.push("team-wiki")
    result = copy.pull("team-wiki")
    assert result["synced"]["modified"] == ["/deploy.md"]
    assert copy.is_protected("team-wiki")
    assert copy.retrieve("team-wiki", path="/deploy.md")["content"] == "Deploy with make ship.\n"
    hub_head, copy_head = heads(hub, copy)
    assert copy_head == hub_head
    tags = copy.repo(copy.get("team-wiki")).git("tag").stdout.decode().split()
    assert "dream/drm_test" in tags
    copy.protect("team-wiki", writable=True)


def test_push_refuses_uncommitted_changes(setup):
    hub, _, _ = setup
    (Path(hub.get("team-wiki")["mount_path"]) / "loose.md").write_text("x")
    with pytest.raises(StoreError, match="dms store sync team-wiki"):
        hub.push("team-wiki")
    hub.sync("team-wiki", actor="manual")
    hub.push("team-wiki")


def test_pull_refuses_local_changes_and_divergence(setup):
    hub, copy, _ = setup
    hub.push("team-wiki")
    copy.pull("team-wiki")
    loose = Path(copy.get("team-wiki")["mount_path"]) / "local.md"
    loose.write_text("written on the copy")
    with pytest.raises(StoreError, match="not in its history"):
        copy.pull("team-wiki")
    loose.unlink()
    copy.create_memory("team-wiki", "/local.md", "local commit", actor="cli")
    hub.create_memory("team-wiki", "/new.md", "new on the hub", actor="cli")
    hub.push("team-wiki")
    with pytest.raises(StoreError, match="diverged"):
        copy.pull("team-wiki")


def test_rewritten_history_needs_force_push(setup):
    hub, copy, _ = setup
    mem = hub.retrieve("team-wiki", path="/deploy.md")
    hub.update_memory("team-wiki", mem["id"], content="v2\n", actor="cli")
    hub.push("team-wiki")
    copy.pull("team-wiki")
    first = [v for v in hub.list_versions("team-wiki", mem["id"])
             if v["operation"] == "created"][0]
    hub.redact_version("team-wiki", first["id"])
    with pytest.raises(StoreError, match="push of team-wiki"):
        hub.push("team-wiki")
    assert hub.push("team-wiki", force=True)["forced"]
    with pytest.raises(StoreError, match="diverged"):
        copy.pull("team-wiki")


def test_display_url_hides_credentials():
    assert display_url("https://user:secret@example.com/r.git") == "https://example.com/r.git"
    assert display_url("git@example.com:team/r.git") == "git@example.com:team/r.git"
    assert display_url("/srv/git/r.git") == "/srv/git/r.git"


def test_cli_remote_push_pull(setup, home, tmp_path, capsys):
    _, _, bare = setup
    assert cli.main(["--home", str(home.home), "store", "remote", "team-wiki"]) == 0
    assert json.loads(capsys.readouterr().out)["remote"] == str(bare)
    assert cli.main(["--home", str(home.home), "store", "push", "team-wiki"]) == 0
    capsys.readouterr()
    copy_home = str(tmp_path / "copy-home")
    assert cli.main(["--home", copy_home, "store", "pull", "team-wiki"]) == 0
    assert json.loads(capsys.readouterr().out)["fast_forward"] is True
    assert cli.main(["--home", copy_home, "store", "remote", "team-wiki", "--unset"]) == 0
    capsys.readouterr()
    assert cli.main(["--home", copy_home, "store", "pull", "team-wiki"]) == 2
