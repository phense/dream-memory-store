"""Standing instructions per store, kept as files in ``DMS_HOME/instructions/``.

- ``<slug>.md``: the store's rules. Every dream that writes the store (nightly, inbox, manual,
  organize-only) passes them to the analyzers and the organizer as ``<store_rules>``, ahead of
  the run's own ``--instructions``. Use them for what a store must never hold, for example
  private values in a store that many projects share.
- ``<slug>.inbox.md``: what the notes in ``DMS_HOME/inbox/<slug>/`` are and how to merge them;
  read by :mod:`dream_memory_store.inbox` for that store's plain inbox notes.

The files live outside the store, so the dreaming agents (which may write only inside the
store) cannot change them. A dream of a clone (a new output store) uses the rules of the store
it was cloned from. No file, no rules: the prompts stay exactly as before.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .config import Paths
from .store import StoreError

MAX_RULES_BYTES = 16_000
MAX_CLONE_HOPS = 5


@dataclass(frozen=True)
class StoreText:
    text: str
    file: Path

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()

    def record(self) -> dict:
        return {"file": str(self.file), "sha256": self.sha256}


def instructions_dir(paths: Paths) -> Path:
    return paths.home / "instructions"


def _read(path: Path) -> StoreText | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return None
    if len(text.encode()) > MAX_RULES_BYTES:  # never cut rules silently
        raise ValueError(f"{path} is larger than {MAX_RULES_BYTES} bytes; shorten it")
    return StoreText(text, path)


def store_rules(paths: Paths, stores, store: dict) -> StoreText | None:
    """The rules file of ``store``, or of the store it was cloned from (a few hops at most)."""
    current = store
    for _ in range(MAX_CLONE_HOPS):
        found = _read(instructions_dir(paths) / f"{current['slug']}.md")
        if found:
            return found
        parent = (current.get("metadata") or {}).get("cloned_from")
        if not parent:
            return None
        try:
            current = stores.get(parent)
        except StoreError:  # the source store is gone
            return None
    return None


def inbox_instructions(paths: Paths, store: dict) -> StoreText | None:
    return _read(instructions_dir(paths) / f"{store['slug']}.inbox.md")


def rules_block(rules: StoreText | None) -> str:
    if rules is None:
        return ""
    return (
        "Standing rules of this memory store, set by its owner. They hold for every dream of"
        " this store: for what you write, what you keep and what you leave out, and they take"
        " precedence over any run preferences that follow. When an existing memory file breaks"
        " them, remove the offending values and keep the rest of the line. Files named as fixed"
        " are excluded from this cleanup: leave them unchanged even when they break these"
        " rules; they are cleaned by hand:\n"
        f"<store_rules>\n{rules.text}\n</store_rules>\n\n"
    )
