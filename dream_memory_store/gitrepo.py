"""Git history for a memory store, kept outside the mount.

Every store gets a repository at ``<home>/git/<slug>.git`` whose work tree is the store's
mount. The repository lives outside the mount, so agents never see ``.git`` in their Glob or
Grep results and the read-only protection of the mount stays untouched.

Nobody commits by hand. ``Stores`` commits at the points where a unit of change is complete:

- each memory-API write (create, update, rename, delete) is one commit,
- each ``sync`` that finds changes is one commit, attributed to the actor that made them
  (one analyzer group, one organizer pass, a stub sweep, a live session),
- an in-place dream tags the state it starts from ``pre-dream/<id>``,
- a completed dream is tagged ``dream/<id>``.

Commit messages say who changed what; for dream steps the body carries the agents' own
summaries. The SQLite version table stays the record the API serves; the repository mirrors
it and is rebuilt from it when a version is redacted, so redacted text leaves git as well.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

COMMITTER = ("Dream-Memory-Store", "dms@localhost")
EXCLUDES = ".*.dms-tmp\n"
REMOTE = "origin"
NETWORK_ENV = ("GIT_SSH", "GIT_ASKPASS", "GIT_TERMINAL_PROMPT", "GIT_SSL_")


class GitError(RuntimeError):
    pass


def git_available() -> bool:
    return shutil.which("git") is not None


def actor_email(actor: str) -> str:
    local = "".join(c if c.isalnum() or c in "._-" else "-" for c in actor)[:60] or "actor"
    return f"{local}@dream-memory-store.local"


def _unix(stamp: str | None) -> str | None:
    if not stamp:
        return None
    return str(int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()))


@dataclass
class Change:
    """One commit-sized unit of change, as recorded in the ``changes`` table."""

    actor: str
    subject: str
    body: str
    created_at: str
    ops: list[tuple[str, str, str | None, str | None]]  # (operation, path, content, old_path)


class StoreRepo:
    def __init__(self, git_dir: Path, work_tree: Path):
        self.git_dir = Path(git_dir)
        self.work_tree = Path(work_tree)

    # --- plumbing -------------------------------------------------------------------------

    def _env(self, actor: str | None = None, date: str | None = None,
             network: bool = False) -> dict:
        # Network calls (push, fetch) keep the user's git configuration and SSH settings, so
        # credential helpers, url rewrites and GIT_SSH_COMMAND work; everything else runs
        # without personal configuration.
        keep = NETWORK_ENV if network else ()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("GIT_") or k.startswith(keep)}
        if not network:
            env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        env.update({"GIT_COMMITTER_NAME": COMMITTER[0], "GIT_COMMITTER_EMAIL": COMMITTER[1],
                    "GIT_AUTHOR_NAME": actor or COMMITTER[0],
                    "GIT_AUTHOR_EMAIL": actor_email(actor) if actor else COMMITTER[1],
                    "LC_ALL": "C"})
        when = _unix(date)
        if when:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"{when} +0000"
        return env

    def git(self, *args: str, actor: str | None = None, date: str | None = None,
            stdin: str | bytes | None = None, check: bool = True,
            git_dir: Path | None = None, network: bool = False) -> subprocess.CompletedProcess:
        cmd = ["git", f"--git-dir={git_dir or self.git_dir}", f"--work-tree={self.work_tree}",
               "-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgsign=false",
               "-c", "core.quotepath=false", *args]
        data = stdin.encode("utf-8") if isinstance(stdin, str) else stdin
        proc = subprocess.run(cmd, input=data, capture_output=True,
                              env=self._env(actor, date, network), cwd=self.git_dir.parent)
        if check and proc.returncode != 0:
            raise GitError(f"git {' '.join(args[:2])}: "
                           f"{proc.stderr.decode('utf-8', 'replace').strip()[-400:]}")
        return proc

    def exists(self) -> bool:
        return (self.git_dir / "HEAD").exists()

    def ensure(self, git_dir: Path | None = None) -> None:
        target = git_dir or self.git_dir
        if (target / "HEAD").exists():
            self._drop_worktree(target)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main", git_dir=target)
        self._drop_worktree(target)
        self.git("config", "core.bare", "false", git_dir=target)
        self.git("config", "gc.auto", "256", git_dir=target)
        (target / "info").mkdir(exist_ok=True)
        (target / "info" / "exclude").write_text(EXCLUDES, encoding="utf-8")

    def _drop_worktree(self, target: Path) -> None:
        """Remove ``core.worktree``, which ``git --work-tree=... init`` writes.

        Every call passes ``--work-tree`` anyway. An absolute path in the config would tie
        the repository to one machine: after ``DMS_HOME`` moves, plain git commands on it
        (``git upload-pack`` when someone fetches over SSH) fail with "Invalid path".
        """
        config = target / "config"
        try:
            text = config.read_text(encoding="utf-8")
        except OSError:
            return
        if "worktree" in text:
            self.git("config", "--unset-all", "core.worktree", git_dir=target, check=False)

    # --- normal operation -----------------------------------------------------------------

    def commit(self, actor: str, subject: str, body: str = "", date: str | None = None) -> str | None:
        """Stage the whole mount and commit it; ``None`` when nothing changed."""
        self.ensure()
        self.git("add", "-A", "--", ".")
        if self.git("diff", "--cached", "--quiet", check=False).returncode == 0:
            return None
        message = subject.strip() + ("\n\n" + body.strip() if body.strip() else "") + "\n"
        self.git("commit", "-q", "--no-verify", "-F", "-", stdin=message, actor=actor, date=date)
        return self.head()

    def head(self) -> str | None:
        proc = self.git("rev-parse", "--verify", "-q", "HEAD", check=False)
        return proc.stdout.decode().strip() or None

    def tag(self, name: str, ref: str = "HEAD") -> str | None:
        """Point ``name`` at ``ref``; returns the tagged commit, or ``None`` without a HEAD."""
        head = self.head()
        if not head:
            return None
        self.git("tag", "-f", name, ref)
        return self.git("rev-parse", "--verify", "-q", f"{name}^{{commit}}").stdout.decode().strip()

    def clone_from(self, source: "StoreRepo") -> None:
        """Start this repository with the full history of ``source``."""
        if not source.exists() or not source.head():
            self.ensure()
            return
        self.git_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", "--bare", "--no-local", str(source.git_dir),
                        str(self.git_dir)], check=True, capture_output=True, env=self._env())
        self.git("config", "core.bare", "false")
        self.git("remote", "remove", "origin", check=False)
        (self.git_dir / "info").mkdir(exist_ok=True)
        (self.git_dir / "info" / "exclude").write_text(EXCLUDES, encoding="utf-8")
        self.git("reset", "-q")  # index from HEAD; the work tree is left alone

    def log(self, limit: int = 20) -> list[dict]:
        if not self.exists() or not self.head():
            return []
        fmt = "%x1e%H%x1f%an%x1f%aI%x1f%s%x1f%D"
        out = self.git("log", f"-n{limit}", f"--format={fmt}", "--shortstat").stdout.decode()
        entries = []
        for chunk in out.split("\x1e"):
            chunk = chunk.strip()
            if not chunk:
                continue
            head, _, stat = chunk.partition("\n")
            sha, author, date, subject, refs = (head.split("\x1f") + [""] * 5)[:5]
            entries.append({"commit": sha, "actor": author, "date": date, "subject": subject,
                            "refs": refs, "stat": stat.strip()})
        return entries

    # --- sharing through a remote ----------------------------------------------------------

    def remote_url(self) -> str | None:
        proc = self.git("remote", "get-url", REMOTE, check=False)
        if proc.returncode != 0:
            return None
        return proc.stdout.decode().strip() or None

    def set_remote(self, url: str | None) -> None:
        self.ensure()
        if url is None:
            if self.remote_url():
                self.git("remote", "remove", REMOTE)
        elif self.remote_url():
            self.git("remote", "set-url", REMOTE, url)
        else:
            self.git("remote", "add", REMOTE, url)

    def dirty(self) -> list[str]:
        """``git status --porcelain`` lines: files in the mount that differ from HEAD."""
        out = self.git("status", "--porcelain", "--untracked-files=all").stdout
        return [line for line in out.decode("utf-8", "replace").splitlines() if line]

    def push(self, force: bool = False) -> None:
        """Push ``main`` and all tags to the remote."""
        self.git("push", *(["--force"] if force else []), REMOTE, "refs/heads/main:refs/heads/main",
                 network=True)
        self.git("push", *(["--force"] if force else []), REMOTE, "refs/tags/*:refs/tags/*",
                 network=True)

    def fetch(self) -> str | None:
        """Fetch the remote's ``main`` and tags; returns the fetched commit, if any."""
        self.git("fetch", "--quiet", "--force", "--tags", REMOTE,
                 f"+refs/heads/main:refs/remotes/{REMOTE}/main", network=True)
        proc = self.git("rev-parse", "--verify", "-q", f"refs/remotes/{REMOTE}/main",
                        check=False)
        return proc.stdout.decode().strip() or None

    def is_ancestor(self, older: str, newer: str) -> bool:
        return self.git("merge-base", "--is-ancestor", older, newer,
                        check=False).returncode == 0

    def fast_forward(self, commit: str) -> None:
        """Move ``main``, the index and the work tree to ``commit`` (a descendant of HEAD)."""
        self.git("merge", "--ff-only", "--quiet", commit)

    def remove(self) -> None:
        if self.git_dir.exists():
            shutil.rmtree(self.git_dir)

    # --- rebuild (backfill and redaction) -------------------------------------------------

    def rebuild(self, changes: list[Change], tags: dict[str, int]) -> list[str | None]:
        """Replace the repository with one replayed from recorded changes.

        ``tags`` maps a tag name to the index of the change it points at. The old repository
        is removed afterwards, so content no longer present in ``changes`` is gone from git.
        Returns the commit of each change, in order.
        """
        fresh = self.git_dir.with_name(self.git_dir.name + ".rebuild")
        if fresh.exists():
            shutil.rmtree(fresh)
        self.ensure(git_dir=fresh)
        stream = bytearray()
        for n, change in enumerate(changes, 1):
            when = _unix(change.created_at) or "0"
            message = (change.subject.strip()
                       + ("\n\n" + change.body.strip() if change.body.strip() else "") + "\n")
            msg = message.encode("utf-8")
            stream += b"commit refs/heads/main\n"
            stream += f"mark :{n}\n".encode()
            stream += (f"author {change.actor} <{actor_email(change.actor)}> {when} +0000\n"
                       .encode("utf-8"))
            stream += f"committer {COMMITTER[0]} <{COMMITTER[1]}> {when} +0000\n".encode()
            stream += f"data {len(msg)}\n".encode() + msg + b"\n"
            for operation, path, content, old_path in change.ops:
                rel = _quote(path.lstrip("/"))
                if old_path and old_path != path:
                    stream += f"D {_quote(old_path.lstrip('/'))}\n".encode("utf-8")
                if operation == "deleted":
                    stream += f"D {rel}\n".encode("utf-8")
                    continue
                body = (content or "").encode("utf-8")
                stream += f"M 100644 inline {rel}\n".encode("utf-8")
                stream += f"data {len(body)}\n".encode() + body + b"\n"
            stream += b"\n"
        for name, index in tags.items():
            if 1 <= index <= len(changes):
                stream += f"reset refs/tags/{name}\nfrom :{index}\n\n".encode("utf-8")
        shas: list[str | None] = [None] * len(changes)
        if changes:
            marks = fresh / "dms-marks"
            self.git("fast-import", "--quiet", "--force", f"--export-marks={marks}",
                     stdin=bytes(stream), git_dir=fresh)
            for line in marks.read_text().splitlines():
                mark, sha = line.split()
                shas[int(mark.lstrip(":")) - 1] = sha
            marks.unlink()
            self.git("reset", "-q", git_dir=fresh)
        old = self.git_dir.with_name(self.git_dir.name + ".old")
        if old.exists():
            shutil.rmtree(old)
        if self.git_dir.exists():
            self.git_dir.rename(old)
        fresh.rename(self.git_dir)
        if old.exists():
            shutil.rmtree(old)
        return shas


def _quote(path: str) -> str:
    if any(c in path for c in ' "\n\\') or path.startswith('"'):
        escaped = path.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return path


def summarize(actor: str, changes: dict) -> tuple[str, str]:
    """Subject and body for a sync commit, from ``Stores.sync``'s change lists."""
    parts = []
    for key, label in (("created", "new"), ("modified", "changed"), ("renamed", "moved"),
                       ("deleted", "removed")):
        if changes.get(key):
            parts.append(f"{len(changes[key])} {label}")
    subject = f"{actor}: " + (", ".join(parts) or "no changes")
    lines = [f"+ {p}" for p in changes.get("created", [])]
    lines += [f"~ {p}" for p in changes.get("modified", [])]
    lines += [f"> {r['from']} -> {r['to']}" for r in changes.get("renamed", [])]
    lines += [f"- {p}" for p in changes.get("deleted", [])]
    if len(lines) > 200:
        lines = lines[:200] + [f"... and {len(lines) - 200} more"]
    return subject, "\n".join(lines)
