"""Memory stores: the Managed Agents memory-store API, kept on the local filesystem.

A store is a directory (its *mount*). Agents read and write it with their file tools, as
they would ``/mnt/memory/<slug>/`` in a Managed Agents session. This module adds what the
directory alone lacks:

- addressing by memory id and path, with create / retrieve / update / delete,
- a ``content_sha256`` precondition for safe concurrent edits,
- an immutable version for every change (audit, point-in-time recovery, redaction),
- ``sync``: changes agents made directly in the mount become versions too,
- ``read_only`` enforced at filesystem level (``protect``),
- the 10,000-memory limit per store,
- a git history per store, committed automatically at each completed change (``gitrepo``).
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import sys
from pathlib import Path

from . import ids
from .config import Paths
from .db import connect, row
from .gitrepo import Change, GitError, StoreRepo, summarize

MAX_MEMORIES = 10_000
MAX_INSTRUCTIONS = 4096


class StoreError(Exception):
    code = "invalid_request"


class NotFound(StoreError):
    code = "not_found"


class Conflict(StoreError):
    code = "conflict"


class PreconditionFailed(StoreError):
    code = "precondition_failed"


class LimitExceeded(StoreError):
    code = "memory_limit_exceeded"


def slugify(name: str) -> str:
    """The mount directory name: lowercased, each non-alphanumeric run made one hyphen."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "store"


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def norm_path(path: str) -> str:
    """A memory path: absolute inside the store, POSIX, no ``..`` or empty segments."""
    if not isinstance(path, str) or not path.strip():
        raise StoreError("path must be a non-empty string")
    raw = "/" + path.strip().lstrip("/")
    parts = raw.split("/")[1:]
    if any(p in ("", ".", "..") for p in parts) or "\x00" in raw:
        raise StoreError(f"invalid memory path: {path!r}")
    return posixpath.normpath(raw)


def norm_prefix(prefix: str) -> str:
    if prefix == "/":
        return "/"
    if not prefix.endswith("/"):
        raise StoreError("path_prefix must end with '/'")
    return norm_path(prefix.rstrip("/")) + "/"


class Stores:
    """The memory-store API over one Dream-Memory-Store home."""

    def __init__(self, paths: Paths):
        self.paths = paths
        self.db = connect(paths.db)

    # --- locking ------------------------------------------------------------------------

    @contextlib.contextmanager
    def lock(self, store_id: str):
        lock_path = self.paths.locks / f"{store_id}.lock"
        with open(lock_path, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    @contextlib.contextmanager
    def tx(self):
        self.db.execute("begin immediate")
        try:
            yield
        except BaseException:
            self.db.execute("rollback")
            raise
        else:
            self.db.execute("commit")

    @contextlib.contextmanager
    def writable(self, store_id: str):
        """Lift filesystem protection for the owner's own API writes, then restore it."""
        was_protected = self.is_protected(store_id)
        if was_protected:
            self.protect(store_id, writable=True)
        try:
            yield
        finally:
            if was_protected:
                self.protect(store_id, writable=False)

    # --- stores -------------------------------------------------------------------------

    def create(self, name: str, description: str = "", metadata: dict | None = None) -> dict:
        if not name.strip():
            raise StoreError("name must not be empty")
        base = slugify(name)
        slug, n = base, 1
        while self.db.execute("select 1 from stores where slug=?", (slug,)).fetchone():
            n += 1
            slug = f"{base}-{n}"
        store_id, stamp = ids.new_id(ids.STORE), ids.now()
        self.db.execute(
            "insert into stores(id,name,slug,description,metadata,created_at,updated_at)"
            " values(?,?,?,?,?,?,?)",
            (store_id, name, slug, description, json.dumps(metadata or {}), stamp, stamp),
        )
        self.mount(self.get(store_id)).mkdir(parents=True, exist_ok=True)
        self._git_ensure(self.get(store_id))
        return self.get(store_id)

    def get(self, ref: str) -> dict:
        r = self.db.execute("select * from stores where id=? or slug=? or name=?", (ref, ref, ref))
        found = r.fetchall()
        if not found:
            raise NotFound(f"memory store not found: {ref}")
        if len(found) > 1:
            raise StoreError(f"ambiguous store reference: {ref}")
        store = row(found[0])
        store["mount_path"] = str(self.mount(store))
        store["memory_count"] = self.db.execute(
            "select count(*) from memories where store_id=? and deleted_at is null", (store["id"],)
        ).fetchone()[0]
        return store

    def list(self, include_archived: bool = False) -> list[dict]:
        q = "select id from stores" + ("" if include_archived else " where archived_at is null")
        return [self.get(r["id"]) for r in self.db.execute(q + " order by created_at")]

    def update(self, ref: str, name: str | None = None, description: str | None = None,
               metadata: dict | None = None) -> dict:
        store = self.get(ref)
        self._writable(store)
        fields = {"updated_at": ids.now()}
        if name is not None:
            fields["name"] = name  # the slug, and so the mount path, stays as created
        if description is not None:
            fields["description"] = description
        if metadata is not None:
            fields["metadata"] = json.dumps(metadata)
        sets = ",".join(f"{k}=?" for k in fields)
        self.db.execute(f"update stores set {sets} where id=?", (*fields.values(), store["id"]))
        return self.get(store["id"])

    def archive(self, ref: str) -> dict:
        """One-way: the store turns read-only and cannot be mounted for writing again."""
        store = self.get(ref)
        if not store["archived_at"]:
            self.db.execute("update stores set archived_at=? where id=?", (ids.now(), store["id"]))
        self.protect(store["id"], writable=False)
        return self.get(store["id"])

    def delete(self, ref: str) -> None:
        store = self.get(ref)
        mount = self.mount(store)
        if mount.exists():
            self.protect(store["id"], writable=True)
            shutil.rmtree(mount)
        self.repo(store).remove()
        with self.tx():
            self.db.execute("delete from changes where store_id=?", (store["id"],))
            self.db.execute("delete from versions where store_id=?", (store["id"],))
            self.db.execute("delete from memories where store_id=?", (store["id"],))
            self.db.execute("delete from stores where id=?", (store["id"],))

    def mount(self, store: dict) -> Path:
        return self.paths.memory_root / store["slug"]

    def repo(self, store: dict) -> StoreRepo:
        return StoreRepo(self.paths.git_root / f"{store['slug']}.git", self.mount(store))

    def _writable(self, store: dict) -> None:
        if store.get("archived_at"):
            raise StoreError(f"memory store {store['id']} is archived (read-only)")

    # --- memories -----------------------------------------------------------------------

    def _file(self, store: dict, path: str) -> Path:
        return self.mount(store) / path.lstrip("/")

    def _memory_row(self, store_id: str, memory_id: str | None = None,
                    path: str | None = None) -> dict:
        if memory_id:
            r = self.db.execute(
                "select * from memories where id=? and store_id=? and deleted_at is null",
                (memory_id, store_id),
            ).fetchone()
        else:
            r = self.db.execute(
                "select * from memories where path=? and store_id=? and deleted_at is null",
                (norm_path(path or ""), store_id),
            ).fetchone()
        if r is None:
            raise NotFound(f"memory not found: {memory_id or path}")
        return row(r)

    def list_memories(self, ref: str, path_prefix: str = "/", depth: int = 0) -> list[dict]:
        store = self.get(ref)
        prefix = norm_prefix(path_prefix)
        if depth not in (0, 1):
            raise StoreError("depth must be 0 (whole subtree) or 1 (immediate children)")
        rows = self.db.execute(
            "select id,path,content_sha256,size,created_at,updated_at from memories"
            " where store_id=? and deleted_at is null and substr(path,1,?)=? order by path",
            (store["id"], len(prefix), prefix),
        ).fetchall()
        items, dirs = [], set()
        for r in rows:
            rest = r["path"][len(prefix):]
            if depth == 1 and "/" in rest:
                dirs.add(prefix + rest.split("/", 1)[0] + "/")
                continue
            items.append({"type": "memory", **dict(r)})
        items.extend({"type": "directory", "path": d} for d in sorted(dirs))
        return items

    def retrieve(self, ref: str, memory_id: str | None = None, path: str | None = None) -> dict:
        store = self.get(ref)
        mem = self._memory_row(store["id"], memory_id, path)
        mem["content"] = self._file(store, mem["path"]).read_text(encoding="utf-8")
        return mem

    def create_memory(self, ref: str, path: str, content: str, actor: str = "api") -> dict:
        store = self.get(ref)
        self._writable(store)
        path = norm_path(path)
        with self.lock(store["id"]):
            self._sync_locked(store, actor="external")
            if self.db.execute(
                "select 1 from memories where store_id=? and path=? and deleted_at is null",
                (store["id"], path),
            ).fetchone():
                raise Conflict(f"memory already exists at {path}; use update")
            self._check_limit(store, adding=1)
            with self.writable(store["id"]):
                self._write(store, path, content)
            mem_id = ids.new_id(ids.MEMORY)
            with self.tx():
                change = self._change(store["id"], actor, f"{actor}: create {path}")
                self._insert_memory(store["id"], mem_id, path, content)
                self._version(store["id"], mem_id, path, "created", content, actor, change)
            self._commit(store, change, actor, f"{actor}: create {path}")
        return self.retrieve(store["id"], memory_id=mem_id)

    def update_memory(self, ref: str, memory_id: str, content: str | None = None,
                      path: str | None = None, precondition_sha256: str | None = None,
                      actor: str = "api") -> dict:
        store = self.get(ref)
        self._writable(store)
        with self.lock(store["id"]):
            self._sync_locked(store, actor="external")
            mem = self._memory_row(store["id"], memory_id)
            if precondition_sha256 and precondition_sha256 != mem["content_sha256"]:
                raise PreconditionFailed(
                    f"content_sha256 mismatch for {memory_id}: re-read the memory and retry"
                )
            new_path = norm_path(path) if path else mem["path"]
            current = self._file(store, mem["path"]).read_text(encoding="utf-8")
            new_content = current if content is None else content
            if new_path != mem["path"] and self.db.execute(
                "select 1 from memories where store_id=? and path=? and deleted_at is null",
                (store["id"], new_path),
            ).fetchone():
                raise Conflict(f"a memory already exists at {new_path}")
            with self.writable(store["id"]):
                if new_path != mem["path"]:
                    self._remove_file(store, mem["path"])
                self._write(store, new_path, new_content)
            operation = "renamed" if new_path != mem["path"] else "modified"
            subject = (f"{actor}: move {mem['path']} -> {new_path}" if operation == "renamed"
                       else f"{actor}: update {new_path}")
            with self.tx():
                change = self._change(store["id"], actor, subject)
                self.db.execute(
                    "update memories set path=?,content_sha256=?,size=?,updated_at=? where id=?",
                    (new_path, sha256(new_content), len(new_content.encode()), ids.now(), memory_id),
                )
                self._version(store["id"], memory_id, new_path, operation, new_content, actor,
                              change)
            self._commit(store, change, actor, subject)
        return self.retrieve(store["id"], memory_id=memory_id)

    def delete_memory(self, ref: str, memory_id: str, actor: str = "api",
                      reason: str = "") -> None:
        """Delete a memory; ``reason`` goes into the body of the change and its git commit."""
        store = self.get(ref)
        self._writable(store)
        with self.lock(store["id"]):
            self._sync_locked(store, actor="external")
            mem = self._memory_row(store["id"], memory_id)
            with self.writable(store["id"]):
                self._remove_file(store, mem["path"])
            subject = f"{actor}: delete {mem['path']}"
            with self.tx():
                change = self._change(store["id"], actor, subject, reason)
                self.db.execute(
                    "update memories set deleted_at=? where id=?", (ids.now(), memory_id)
                )
                self._version(store["id"], memory_id, mem["path"], "deleted", None, actor, change)
            self._commit(store, change, actor, subject, reason)

    # --- versions -----------------------------------------------------------------------

    def list_versions(self, ref: str, memory_id: str | None = None, limit: int = 100) -> list[dict]:
        store = self.get(ref)
        q = ("select id,memory_id,path,operation,content_sha256,size,actor,created_at,redacted_at"
             " from versions where store_id=?")
        args: list = [store["id"]]
        if memory_id:
            q += " and memory_id=?"
            args.append(memory_id)
        q += " order by created_at desc, rowid desc limit ?"
        args.append(limit)
        return [dict(r) for r in self.db.execute(q, args)]

    def retrieve_version(self, ref: str, version_id: str) -> dict:
        store = self.get(ref)
        r = self.db.execute(
            "select * from versions where id=? and store_id=?", (version_id, store["id"])
        ).fetchone()
        if r is None:
            raise NotFound(f"memory version not found: {version_id}")
        return dict(r)

    def redact_version(self, ref: str, version_id: str) -> dict:
        """Scrub a version's content but keep who did what and when."""
        store = self.get(ref)
        version = self.retrieve_version(store["id"], version_id)
        head = self.db.execute(
            "select id from versions where store_id=? and memory_id=?"
            " order by created_at desc, rowid desc limit 1",
            (store["id"], version["memory_id"]),
        ).fetchone()
        live = self.db.execute(
            "select 1 from memories where id=? and deleted_at is null", (version["memory_id"],)
        ).fetchone()
        if live and head and head["id"] == version_id:
            raise StoreError("the current head of a live memory cannot be redacted; write a new"
                             " version or delete the memory first")
        self.db.execute(
            "update versions set content=NULL, redacted_at=? where id=?", (ids.now(), version_id)
        )
        with self.lock(store["id"]):
            self._rebuild_git(store)  # the redacted text must leave the git history too
        return self.retrieve_version(store["id"], version_id)

    def prune_versions(self, ref: str, older_than_days: int = 30, keep_recent: int = 3) -> int:
        """Drop versions older than the cut-off, keeping each memory's most recent ones."""
        store = self.get(ref)
        cur = self.db.execute(
            """delete from versions where store_id=:s and created_at < strftime('%Y-%m-%dT%H:%M:%SZ',
               'now', :age) and id not in (select id from (select id, row_number() over (
               partition by memory_id order by created_at desc, rowid desc) n from versions
               where store_id=:s) where n <= :keep)""",
            {"s": store["id"], "age": f"-{int(older_than_days)} days", "keep": keep_recent},
        )
        return cur.rowcount

    # --- direct writes in the mount -----------------------------------------------------

    def sync(self, ref: str, actor: str, message: str = "") -> dict:
        """Record what agents changed directly in the mount as versions attributed to ``actor``.

        A sync that finds changes is one commit; ``message`` (for example the agents' own
        summaries of what they did) goes into its body above the list of files.
        """
        store = self.get(ref)
        with self.lock(store["id"]):
            return self._sync_locked(store, actor, message)

    def _sync_locked(self, store: dict, actor: str, message: str = "") -> dict:
        mount = self.mount(store)
        on_disk: dict[str, tuple[str, str]] = {}
        for file in sorted(mount.rglob("*")) if mount.exists() else []:
            if file.is_symlink() or not file.is_file():
                continue
            rel = "/" + file.relative_to(mount).as_posix()
            try:
                text = file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = file.read_bytes().decode("utf-8", errors="replace")
            on_disk[rel] = (sha256(text), text)
        live = {
            r["path"]: dict(r)
            for r in self.db.execute(
                "select * from memories where store_id=? and deleted_at is null", (store["id"],)
            )
        }
        created = [p for p in on_disk if p not in live]
        deleted = [p for p in live if p not in on_disk]
        modified = [p for p in on_disk if p in live and live[p]["content_sha256"] != on_disk[p][0]]
        renamed: list[tuple[str, str]] = []
        by_sha = {live[p]["content_sha256"]: p for p in deleted}
        for p in list(created):
            old = by_sha.pop(on_disk[p][0], None)
            if old is not None:
                renamed.append((old, p))
                created.remove(p)
                deleted.remove(old)
        if len(live) - len(deleted) + len(created) > MAX_MEMORIES:
            raise LimitExceeded(
                f"store {store['id']} would exceed {MAX_MEMORIES} memories; prune or dream first"
            )
        result = {
            "created": created,
            "modified": modified,
            "renamed": [{"from": a, "to": b} for a, b in renamed],
            "deleted": deleted,
        }
        if not (created or modified or renamed or deleted):
            return result
        subject, files = summarize(actor, result)
        body = (message.strip() + "\n\n" + files) if message.strip() else files
        stamp = ids.now()
        with self.tx():
            change = self._change(store["id"], actor, subject, body)
            for p in created:
                mem_id = ids.new_id(ids.MEMORY)
                self._insert_memory(store["id"], mem_id, p, on_disk[p][1])
                self._version(store["id"], mem_id, p, "created", on_disk[p][1], actor, change)
            for p in modified:
                mem = live[p]
                self.db.execute(
                    "update memories set content_sha256=?,size=?,updated_at=? where id=?",
                    (on_disk[p][0], len(on_disk[p][1].encode()), stamp, mem["id"]),
                )
                self._version(store["id"], mem["id"], p, "modified", on_disk[p][1], actor, change)
            for old, new in renamed:
                mem = live[old]
                self.db.execute(
                    "update memories set path=?,updated_at=? where id=?", (new, stamp, mem["id"])
                )
                self._version(store["id"], mem["id"], new, "renamed", on_disk[new][1], actor,
                              change)
            for p in deleted:
                mem = live[p]
                self.db.execute("update memories set deleted_at=? where id=?", (stamp, mem["id"]))
                self._version(store["id"], mem["id"], p, "deleted", None, actor, change)
        self._commit(store, change, actor, subject, body)
        return result

    # --- copies -------------------------------------------------------------------------

    def clone(self, ref: str, name: str, description: str | None = None,
              actor: str = "clone") -> dict:
        source = self.get(ref)
        self.sync(source["id"], actor="external")
        target = self.create(name, source["description"] if description is None else description,
                             metadata={**(source.get("metadata") or {}), "cloned_from": source["id"]})
        src, dst = self.mount(source), self.mount(target)
        try:
            self.repo(target).remove()
            self.repo(target).clone_from(self.repo(source))
        except (GitError, OSError) as exc:
            self._git_warn(target, exc)
        for file in sorted(src.rglob("*")):
            if file.is_file() and not file.is_symlink():
                out = dst / file.relative_to(src)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, out)
                out.chmod(0o644)
        self.sync(target["id"], actor=actor)
        return self.get(target["id"])

    def snapshot(self, ref: str, dest: Path) -> Path:
        store = self.get(ref)
        src = self.mount(store)
        dest.mkdir(parents=True, exist_ok=True)
        for file in sorted(src.rglob("*")):
            if file.is_file() and not file.is_symlink():
                out = dest / file.relative_to(src)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, out)
        return dest

    def import_dir(self, ref: str, source: Path, actor: str = "import") -> dict:
        store = self.get(ref)
        self._writable(store)
        dst = self.mount(store)
        with self.writable(store["id"]):
            for file in sorted(Path(source).rglob("*")):
                if file.is_file() and not file.is_symlink():
                    out = dst / file.relative_to(source)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(file, out)
            return self.sync(store["id"], actor=actor)

    # --- access ---------------------------------------------------------------------------

    def protect(self, ref: str, writable: bool) -> None:
        """Filesystem-level access: read_only mounts reject writes (files 0444, dirs 0555)."""
        store = self.get(ref)
        mount = self.mount(store)
        if not mount.exists():
            return
        file_mode, dir_mode = (0o644, 0o755) if writable else (0o444, 0o555)
        entries = sorted(mount.rglob("*"), key=lambda p: len(p.parts), reverse=not writable)
        if writable:
            mount.chmod(dir_mode)
        for entry in entries:
            if entry.is_symlink():
                continue
            entry.chmod(dir_mode if entry.is_dir() else file_mode)
        if not writable:
            mount.chmod(dir_mode)

    def is_protected(self, ref: str) -> bool:
        mount = self.mount(self.get(ref))
        return mount.exists() and not (mount.stat().st_mode & stat.S_IWUSR)

    # --- git history ----------------------------------------------------------------------

    def tag(self, ref: str, name: str) -> str | None:
        """Tag the store's HEAD; returns the tagged commit, or ``None`` when the store has no
        commit yet or git failed (a warning is printed for the latter)."""
        store = self.get(ref)
        try:
            return self.repo(store).tag(name)
        except (GitError, OSError) as exc:
            self._git_warn(store, exc)
            return None

    def last_change(self, ref: str) -> str | None:
        """The id of the store's most recent recorded change."""
        store = self.get(ref)
        r = self.db.execute("select id from changes where store_id=?"
                            " order by created_at desc, rowid desc limit 1", (store["id"],)).fetchone()
        return r["id"] if r else None

    def git_log(self, ref: str, limit: int = 20) -> list[dict]:
        return self.repo(self.get(ref)).log(limit)

    def rebuild_git(self, ref: str) -> dict:
        """Recreate a store's git history from its recorded versions (backfill or repair)."""
        store = self.get(ref)
        with self.lock(store["id"]):
            commits = self._rebuild_git(store)
        return {"store": store["id"], "commits": commits, "head": self.repo(store).head()}

    # --- sharing through a git remote ------------------------------------------------------

    def set_remote(self, ref: str, url: str | None) -> dict:
        """Record ``url`` as the store's remote (metadata ``remote`` and git ``origin``);
        ``None`` removes both."""
        store = self.get(ref)
        if url is not None and not url.strip():
            raise StoreError("remote URL must not be empty")
        metadata = dict(store.get("metadata") or {})
        if url is None:
            metadata.pop("remote", None)
        else:
            metadata["remote"] = url.strip()
        try:
            self.repo(store).set_remote(url.strip() if url else None)
        except (GitError, OSError) as exc:
            raise StoreError(f"cannot set the git remote of {store['slug']}: {exc}") from exc
        self.db.execute("update stores set metadata=?, updated_at=? where id=?",
                        (json.dumps(metadata), ids.now(), store["id"]))
        return {"store": store["id"], "slug": store["slug"], "remote": metadata.get("remote")}

    def _remote_repo(self, store: dict) -> tuple[StoreRepo, str]:
        url = (store.get("metadata") or {}).get("remote")
        if not url:
            raise StoreError(f"store {store['slug']} has no remote; set one with"
                             f" `dms store remote {store['slug']} <url>`")
        repo = self.repo(store)
        if repo.remote_url() != url:
            repo.set_remote(url)
        return repo, url

    def push(self, ref: str, force: bool = False) -> dict:
        """Push the store's ``main`` and tags to its remote. Refused while the mount holds
        changes that are not committed yet: sync them first."""
        store = self.get(ref)
        with self.lock(store["id"]):
            repo, url = self._remote_repo(store)
            try:
                if not repo.head():
                    raise StoreError(f"store {store['slug']} has no commit to push yet")
                dirty = repo.dirty()
                if dirty:
                    raise StoreError(
                        f"store {store['slug']} has {len(dirty)} uncommitted change(s) in its"
                        f" directory; run `dms store sync {store['slug']}` first")
                repo.push(force=force)
            except GitError as exc:
                raise StoreError(f"push of {store['slug']} to {display_url(url)} failed: {exc}")
            return {"store": store["id"], "remote": url, "head": repo.head(), "forced": force}

    def pull(self, ref: str) -> dict:
        """Fetch the remote and fast-forward the mount to it, then record what arrived as
        versions with actor ``pull:<remote>``.

        Only a fast-forward is done: a store whose history has commits the remote lacks is
        refused. The merge leaves the work tree equal to the new HEAD, so the sync records the
        versions without a second commit. Protection of the directory is lifted for the merge
        and restored afterwards."""
        store = self.get(ref)
        with self.lock(store["id"]):
            repo, url = self._remote_repo(store)
            actor = f"pull:{display_url(url)}"
            try:
                before = repo.head()
                dirty = repo.dirty()
                if dirty:
                    raise StoreError(
                        f"store {store['slug']} has {len(dirty)} change(s) in its directory"
                        " that are not in its history; a pulled copy must not be written"
                        " locally. Record them with `dms store sync` and push them from the"
                        " host that dreams, or remove them, then pull again")
                fetched = repo.fetch()
                if not fetched:
                    raise StoreError(f"the remote {display_url(url)} has no main branch yet")
                if before and before != fetched and not repo.is_ancestor(before, fetched):
                    raise StoreError(
                        f"store {store['slug']} and {display_url(url)} have diverged: the"
                        " local history has commits the remote lacks, or the remote history"
                        " was rewritten (redaction, git-rebuild). Only fast-forward pulls are"
                        " done. Push from this host if it is the one that dreams; otherwise"
                        " start a fresh copy (dms store create, remote, pull)")
                if before != fetched:
                    with self.writable(store["id"]):
                        repo.fast_forward(fetched)
            except GitError as exc:
                raise StoreError(f"pull of {store['slug']} from {display_url(url)} failed:"
                                 f" {exc}")
            synced = self._sync_locked(store, actor=actor,
                                       message=f"Pulled from {display_url(url)}.")
            changed = any(synced[k] for k in synced)
            if changed:
                change = self.db.execute(
                    "select id from changes where store_id=? order by created_at desc,"
                    " rowid desc limit 1", (store["id"],)).fetchone()
                self.db.execute("update changes set commit_sha=? where id=?",
                                (fetched, change["id"]))
            return {"store": store["id"], "remote": url, "before": before, "after": fetched,
                    "fast_forward": before != fetched, "synced": synced}

    def _rebuild_git(self, store: dict) -> int:
        groups: list[tuple[str | None, list]] = []
        key_of: dict = {}
        for v in self.db.execute(
            "select * from versions where store_id=? order by rowid", (store["id"],)
        ):
            key = v["change_id"] or ("legacy", v["actor"], v["created_at"])
            if not groups or key_of.get(id(groups[-1])) != key:
                groups.append((v["change_id"], []))
                key_of[id(groups[-1])] = key
            groups[-1][1].append(v)
        recorded = {r["id"]: r for r in self.db.execute(
            "select * from changes where store_id=?", (store["id"],))}
        changes, change_ids, path_of = [], [], {}
        for change_id, versions in groups:
            ops = []
            counts = {"created": [], "modified": [], "renamed": [], "deleted": []}
            for v in versions:
                content = v["content"]
                if content is None and v["operation"] != "deleted":
                    content = f"[redacted {v['id']} at {v['redacted_at']}]\n"
                old = path_of.get(v["memory_id"])
                ops.append((v["operation"], v["path"], content, old))
                path_of[v["memory_id"]] = v["path"]
                counts[v["operation"]].append(
                    {"from": old, "to": v["path"]} if v["operation"] == "renamed" else v["path"])
            rec = recorded.get(change_id)
            if rec:
                subject, body = rec["subject"], rec["body"]
            else:
                subject, body = summarize(versions[0]["actor"], counts)
            changes.append(Change(actor=versions[0]["actor"], subject=subject, body=body,
                                  created_at=versions[0]["created_at"], ops=ops))
            change_ids.append(change_id)
        tags = {}
        for d in self.db.execute("select id, outputs, ended_at from dreams where status="
                                 "'completed' and ended_at is not null"):
            try:
                outputs = json.loads(d["outputs"] or "[]")
            except json.JSONDecodeError:
                continue
            if not any(o.get("memory_store_id") == store["id"] for o in outputs):
                continue
            last = 0
            for n, c in enumerate(changes, 1):
                if c.created_at <= d["ended_at"]:
                    last = n
            if last:
                tags[f"dream/{d['id']}"] = last
        tags.update(self._pre_dream_tags(store, changes, change_ids))
        repo = self.repo(store)
        marks = repo.rebuild(changes, tags)
        for change_id, sha in zip(change_ids, marks):
            if change_id and sha:
                self.db.execute("update changes set commit_sha=? where id=?", (sha, change_id))
        repo.commit("rebuild", "rebuild: reconcile history with the mount")
        return len(changes)

    def _pre_dream_tags(self, store: dict, changes: list, change_ids: list) -> dict[str, int]:
        """``pre-dream/<id>`` tags of in-place dreams that set one: at the change the dream
        recorded as its starting point, else at the last change created at or before the
        dream started."""
        tags = {}
        for d in self.db.execute("select id, outputs, report, started_at from dreams"
                                 " where started_at is not null"):
            try:
                outputs = json.loads(d["outputs"] or "[]")
                point = (json.loads(d["report"] or "{}") or {}).get("restore_point") or {}
            except (json.JSONDecodeError, AttributeError):
                continue
            if point.get("type") != "git_tag" or not any(
                    o.get("memory_store_id") == store["id"] for o in outputs):
                continue
            if point.get("change") and point["change"] in change_ids:
                index = change_ids.index(point["change"]) + 1
            else:
                index = 0
                for n, c in enumerate(changes, 1):
                    if c.created_at <= d["started_at"]:
                        index = n
            if index:
                tags[point.get("tag") or f"pre-dream/{d['id']}"] = index
        return tags

    def _git_ensure(self, store: dict) -> None:
        try:
            self.repo(store).ensure()
        except (GitError, OSError) as exc:
            self._git_warn(store, exc)

    def _commit(self, store: dict, change_id: str, actor: str, subject: str,
                body: str = "") -> None:
        """Commit a recorded change. Git trouble never fails the write: the next commit stages
        the whole mount, so the history catches up."""
        try:
            sha = self.repo(store).commit(actor, subject, body)
        except (GitError, OSError) as exc:
            self._git_warn(store, exc)
            return
        if sha:
            self.db.execute("update changes set commit_sha=? where id=?", (sha, change_id))

    @staticmethod
    def _git_warn(store: dict, exc: Exception) -> None:
        print(f"dream-memory-store: git history of {store['slug']} not updated: {exc}",
              file=sys.stderr)

    # --- helpers --------------------------------------------------------------------------

    def _check_limit(self, store: dict, adding: int) -> None:
        count = self.db.execute(
            "select count(*) from memories where store_id=? and deleted_at is null", (store["id"],)
        ).fetchone()[0]
        if count + adding > MAX_MEMORIES:
            raise LimitExceeded(f"store {store['id']} holds {count} of {MAX_MEMORIES} memories")

    def _write(self, store: dict, path: str, content: str) -> None:
        file = self._file(store, path)
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_name(f".{file.name}.dms-tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, file)

    def _remove_file(self, store: dict, path: str) -> None:
        file = self._file(store, path)
        if file.exists():
            file.unlink()
        parent = file.parent
        mount = self.mount(store)
        while parent != mount and parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    def _insert_memory(self, store_id: str, mem_id: str, path: str, content: str) -> None:
        stamp = ids.now()
        self.db.execute(
            "insert into memories(id,store_id,path,content_sha256,size,created_at,updated_at)"
            " values(?,?,?,?,?,?,?)",
            (mem_id, store_id, path, sha256(content), len(content.encode()), stamp, stamp),
        )

    def _change(self, store_id: str, actor: str, subject: str, body: str = "") -> str:
        change_id = ids.new_id(ids.CHANGE)
        self.db.execute(
            "insert into changes(id,store_id,actor,subject,body,created_at) values(?,?,?,?,?,?)",
            (change_id, store_id, actor, subject, body, ids.now()),
        )
        return change_id

    def _version(self, store_id: str, mem_id: str, path: str, operation: str,
                 content: str | None, actor: str, change_id: str | None = None) -> str:
        version_id = ids.new_id(ids.VERSION)
        self.db.execute(
            "insert into versions(id,store_id,memory_id,path,operation,content,content_sha256,"
            "size,actor,created_at,change_id) values(?,?,?,?,?,?,?,?,?,?,?)",
            (version_id, store_id, mem_id, path, operation, content,
             sha256(content) if content is not None else None,
             len(content.encode()) if content is not None else 0, actor, ids.now(), change_id),
        )
        return version_id


def display_url(url: str) -> str:
    """A remote URL without user name or password, for messages and actors."""
    return re.sub(r"^([a-z][a-z0-9+.-]*://)[^/@]*@", r"\1", url, flags=re.I)


def open_stores(paths: Paths) -> Stores:
    return Stores(paths)


__all__ = [
    "Stores", "StoreError", "NotFound", "Conflict", "PreconditionFailed", "LimitExceeded",
    "MAX_MEMORIES", "MAX_INSTRUCTIONS", "slugify", "sha256", "norm_path", "open_stores",
]
