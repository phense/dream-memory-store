"""Where Dream-Memory-Store keeps its data.

Everything lives under one home directory (``DMS_HOME``, default
``~/.local/share/dream-memory-store``):

- ``dms.sqlite``   store, memory, version, session and dream records
- ``memory/<slug>/`` one directory per store: the mount the agents read and write
- ``sessions/``     rendered session transcripts (one text file per session)
- ``records/<dream>/`` each dream's inputs, agent logs, snapshot and report
- ``git/<slug>.git`` each store's git history (work tree = the mount), outside the mount
- ``instructions/<slug>.md`` optional standing rules per store, ``<slug>.inbox.md`` its inbox
  instruction (see ``instructions.py``)
- ``inbox/<slug>/`` notes waiting for ``dms inbox run`` (see ``inbox.py``)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    home: Path

    @property
    def db(self) -> Path:
        return self.home / "dms.sqlite"

    @property
    def memory_root(self) -> Path:
        return self.home / "memory"

    @property
    def sessions(self) -> Path:
        return self.home / "sessions"

    @property
    def records(self) -> Path:
        return self.home / "records"

    @property
    def git_root(self) -> Path:
        return self.home / "git"

    @property
    def locks(self) -> Path:
        return self.home / "locks"

    def ensure(self) -> "Paths":
        for path in (self.home, self.memory_root, self.sessions, self.records, self.locks,
                     self.git_root):
            path.mkdir(parents=True, exist_ok=True)
        for private in (self.home, self.sessions, self.records, self.git_root):
            private.chmod(0o700)
        return self


def builtin_home() -> Path:
    """The data directory when neither ``--home`` nor ``DMS_HOME`` is given."""
    return Path.home() / ".local" / "share" / "dream-memory-store"


def default_home() -> Path:
    value = os.environ.get("DMS_HOME")
    if value:
        return Path(value).expanduser()
    return builtin_home()


def paths(home: Path | None = None) -> Paths:
    """The layout under ``home`` (or ``default_home()``), as an absolute path with symlinks
    resolved: agents and git get the same paths the permission rules name, also for a
    relative ``--home``."""
    return Paths((Path(home) if home else default_home()).expanduser().resolve()).ensure()
