"""Plain notes and logs: one file is one session, kept as written."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..transcript import Transcript
from ._util import mtime_iso

SUFFIXES = {".md", ".txt", ".log", ".markdown"}


def load(ref: str) -> list[Transcript]:
    path = Path(ref)
    files = sorted(p for p in path.rglob("*") if p.suffix in SUFFIXES) if path.is_dir() else [path]
    out = []
    for file in files:
        text = file.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            continue
        verbatim = text.lstrip().startswith("SESSION ")
        out.append(Transcript(
            source="text", external_id=hashlib.sha256(str(file.resolve()).encode()).hexdigest()[:24],
            title=file.name, agent="notes", origin=str(file), created_at=mtime_iso(file),
            updated_at=mtime_iso(file), raw_text=text, verbatim=verbatim,
            notes=[] if verbatim else
            ["This file is plain notes or a log, not a recorded agent session."],
        ))
    return out
