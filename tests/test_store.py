import os
from pathlib import Path

import pytest

from dream_memory_store.store import (
    Conflict,
    PreconditionFailed,
    StoreError,
    Stores,
    norm_path,
    sha256,
    slugify,
)


def test_slug_and_mount(home):
    stores = Stores(home)
    s = stores.create("Demo Memory", "test store")
    assert s["slug"] == "demo-memory"
    assert s["id"].startswith("memstore_01")
    assert Path(s["mount_path"]).is_dir()
    assert stores.create("Demo Memory")["slug"] == "demo-memory-2"
    assert slugify("Hello,  World!!") == "hello-world"


def test_paths_rejected():
    for bad in ("", "/a/../b", "a//b", "/./x"):
        with pytest.raises(StoreError):
            norm_path(bad)
    assert norm_path("notes/todo.md") == "/notes/todo.md"


def test_crud_versions_and_precondition(home):
    stores = Stores(home)
    s = stores.create("prefs")
    mem = stores.create_memory(s["id"], "/preferences/formatting.md", "Always use tabs.")
    assert mem["content"] == "Always use tabs."
    with pytest.raises(Conflict):
        stores.create_memory(s["id"], "/preferences/formatting.md", "again")
    with pytest.raises(PreconditionFailed):
        stores.update_memory(s["id"], mem["id"], content="x", precondition_sha256="0" * 64)
    updated = stores.update_memory(s["id"], mem["id"], content="CORRECTED: 2 spaces.",
                                   precondition_sha256=sha256("Always use tabs."))
    assert updated["content"] == "CORRECTED: 2 spaces."
    renamed = stores.update_memory(s["id"], mem["id"], path="/archive/formatting.md")
    assert renamed["path"] == "/archive/formatting.md"
    assert not (Path(s["mount_path"]) / "preferences").exists()
    ops = [v["operation"] for v in stores.list_versions(s["id"], memory_id=mem["id"])]
    assert ops == ["renamed", "modified", "created"]
    stores.delete_memory(s["id"], mem["id"])
    assert stores.list_memories(s["id"]) == []
    assert stores.list_versions(s["id"], memory_id=mem["id"])[0]["operation"] == "deleted"


def test_list_prefix_and_depth(home):
    stores = Stores(home)
    s = stores.create("tree")
    for p in ("/notes/todo.md", "/notes/deep/x.md", "/notes-archive/todo.md", "/top.md"):
        stores.create_memory(s["id"], p, p)
    paths = [m["path"] for m in stores.list_memories(s["id"], "/notes/")]
    assert paths == ["/notes/deep/x.md", "/notes/todo.md"]
    shallow = stores.list_memories(s["id"], "/notes/", depth=1)
    assert {m["path"] for m in shallow} == {"/notes/todo.md", "/notes/deep/"}
    with pytest.raises(StoreError):
        stores.list_memories(s["id"], "/notes")


def test_sync_records_direct_writes(home):
    stores = Stores(home)
    s = stores.create("direct")
    mount = Path(s["mount_path"])
    (mount / "a.md").write_text("alpha")
    (mount / "sub").mkdir()
    (mount / "sub" / "b.md").write_text("beta")
    first = stores.sync(s["id"], actor="sesn_x")
    assert sorted(first["created"]) == ["/a.md", "/sub/b.md"]
    (mount / "a.md").write_text("alpha 2")
    os.rename(mount / "sub" / "b.md", mount / "c.md")
    second = stores.sync(s["id"], actor="sesn_y")
    assert second["modified"] == ["/a.md"]
    assert second["renamed"] == [{"from": "/sub/b.md", "to": "/c.md"}]
    actors = {v["actor"] for v in stores.list_versions(s["id"])}
    assert actors == {"sesn_x", "sesn_y"}


def test_redact_rules(home):
    stores = Stores(home)
    s = stores.create("redact")
    mem = stores.create_memory(s["id"], "/k.md", "token: hunter2hunter2")
    head = stores.list_versions(s["id"], memory_id=mem["id"])[0]["id"]
    with pytest.raises(StoreError):
        stores.redact_version(s["id"], head)
    stores.update_memory(s["id"], mem["id"], content="the deploy token")
    redacted = stores.redact_version(s["id"], head)
    assert redacted["content"] is None and redacted["redacted_at"]
    assert redacted["operation"] == "created"


def test_protect_and_archive(home):
    stores = Stores(home)
    s = stores.create("ro")
    stores.create_memory(s["id"], "/x.md", "x")
    stores.protect(s["id"], writable=False)
    with pytest.raises(PermissionError):
        (Path(s["mount_path"]) / "x.md").write_text("changed")
    # the owner's API writes still work and keep the protection
    stores.create_memory(s["id"], "/y.md", "y")
    assert stores.is_protected(s["id"])
    stores.archive(s["id"])
    with pytest.raises(StoreError):
        stores.create_memory(s["id"], "/z.md", "z")


def test_clone_is_independent(home):
    stores = Stores(home)
    s = stores.create("src")
    stores.create_memory(s["id"], "/a.md", "a")
    c = stores.clone(s["id"], "copy")
    (Path(c["mount_path"]) / "a.md").write_text("changed in copy")
    assert stores.retrieve(s["id"], path="/a.md")["content"] == "a"
    assert c["memory_count"] == 1
