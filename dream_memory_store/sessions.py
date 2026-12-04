"""Session registry: transcripts from any source, rendered once and addressed by ``sesn_`` ids.

A dream takes up to 100 session ids. Importing renders each source session to the common
plain-text format and keeps it under ``<home>/sessions/<id>.txt``; re-importing a session
whose content changed updates it in place (same id, new ``updated_at``).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

from . import adapters, ids
from .config import Paths
from .db import connect, row
from .transcript import Limits, Transcript, render


class Sessions:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.db = connect(paths.db)

    def file(self, session_id: str) -> Path:
        return self.paths.sessions / f"{session_id}.txt"

    def get(self, session_id: str) -> dict:
        r = row(self.db.execute(
            "select * from sessions where id=? or external_id=?", (session_id, session_id)
        ).fetchone())
        if r is None:
            raise KeyError(f"session not found: {session_id}")
        return r

    def text(self, session_id: str) -> str:
        return self.file(self.get(session_id)["id"]).read_text(encoding="utf-8")

    def list(self, source: str | None = None, project: str | None = None,
             since: str | None = None, limit: int | None = None) -> list[dict]:
        q, args = "select * from sessions where 1=1", []
        if source:
            q += " and source=?"
            args.append(source)
        if project:
            q += " and project like ?"
            args.append("%" + project.replace("*", "%") + "%")  # substring, as in import
        if since:
            q += " and imported_at >= ?"
            args.append(since)
        q += " order by created_at, title, id"
        if limit:
            q += " limit ?"
            args.append(limit)
        return [row(r) for r in self.db.execute(q, args)]

    def add(self, t: Transcript, limits: Limits | None = None) -> tuple[dict, str]:
        """Register or refresh one transcript. Returns (session, 'created'|'updated'|'unchanged')."""
        existing = self.db.execute(
            "select * from sessions where source=? and external_id=?", (t.source, t.external_id)
        ).fetchone()
        session_id = existing["id"] if existing else ids.new_id(ids.SESSION)
        text = render(t, session_id, limits)
        digest = hashlib.sha256(text.encode()).hexdigest()
        stamp = ids.now()
        if existing and existing["digest"] == digest:
            return row(existing), "unchanged"
        out = self.file(session_id)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.chmod(0o600)
        os.replace(tmp, out)
        meta = json.dumps(t.metadata or {})
        if existing:
            self.db.execute(
                "update sessions set title=?,agent=?,model=?,project=?,origin=?,updated_at=?,"
                "imported_at=?,size=?,digest=?,metadata=? where id=?",
                (t.title, t.agent, t.model, t.project, t.origin, t.updated_at or stamp, stamp,
                 len(text.encode()), digest, meta, session_id),
            )
            state = "updated"
        else:
            self.db.execute(
                "insert into sessions(id,source,external_id,title,agent,model,project,origin,"
                "created_at,updated_at,imported_at,size,digest,metadata)"
                " values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (session_id, t.source, t.external_id, t.title, t.agent, t.model, t.project,
                 t.origin, t.created_at or stamp, t.updated_at or t.created_at or stamp, stamp,
                 len(text.encode()), digest, meta),
            )
            state = "created"
        return self.get(session_id), state

    def import_text(self, files: list[Path], limits: Limits | None = None) -> dict:
        """Import note files as ``text`` sessions and return the session id of every file,
        unchanged ones included: ``{"counts", "sessions": {path: id}, "errors"}``. Unlike
        ``import_source`` this lets a caller that keeps its own record of what was dreamed
        (``dms nightly``) take a file again whose session exists already."""
        adapter = adapters.get("text")
        counts = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}
        found: dict[str, str] = {}
        errors: list[dict] = []
        for file in files:
            try:
                transcripts = adapter.load(str(file))
            except Exception as exc:  # one unreadable file must not stop the night
                counts["failed"] += 1
                errors.append({"ref": str(file), "error": f"{type(exc).__name__}: {exc}"})
                continue
            if not transcripts:
                counts["skipped"] += 1  # empty file
                continue
            session, state = self.add(transcripts[0], limits)
            counts[state] += 1
            found[str(file)] = session["id"]
        return {"counts": counts, "sessions": found, "errors": errors[:20]}

    def import_source(self, source: str, refs: list[str] | None = None,
                      since: float | None = None, project: str | None = None,
                      limits: Limits | None = None,
                      exclude: list[str] | None = None) -> dict:
        """Import sessions of one source: given references, or everything ``discover`` finds.

        ``project`` keeps only sessions whose project path contains it; ``exclude`` skips
        sessions whose project path contains any of its entries.
        """
        adapter = adapters.get(source)
        if not refs:
            if adapter.discover is None:
                raise ValueError(f"source {source!r} needs explicit paths")
            refs = list(adapter.discover(since))
        counts = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}
        imported: list[str] = []
        errors: list[dict] = []
        for ref in refs:
            try:
                transcripts = adapter.load(ref)
            except Exception as exc:  # one broken file must not stop an import
                counts["failed"] += 1
                errors.append({"ref": ref, "error": f"{type(exc).__name__}: {exc}"})
                continue
            for t in transcripts:
                if project and project.replace("*", "") not in (t.project or ""):
                    counts["skipped"] += 1
                    continue
                if exclude and any(e and e in (t.project or "") for e in exclude):
                    counts["skipped"] += 1
                    continue
                session, state = self.add(t, limits)
                counts[state] += 1
                if state != "unchanged":
                    imported.append(session["id"])
        return {"counts": counts, "sessions": imported, "errors": errors[:20]}


def text_files(patterns: list[str], excludes: list[str] | None = None) -> list[Path]:
    """Files the ``text`` adapter reads (``.md``, ``.txt``, ``.log``, ``.markdown``) that match
    any of the glob ``patterns`` (``~`` expanded, ``**`` recursive) and none of ``excludes``
    (matched against the whole path and the file name), sorted and without duplicates."""
    import fnmatch
    import glob

    from .adapters.text import SUFFIXES
    found: dict[str, Path] = {}
    for pattern in patterns:
        for name in glob.glob(os.path.expanduser(pattern), recursive=True):
            path = Path(name)
            if not path.is_file() or path.suffix not in SUFFIXES:
                continue
            full = str(path.resolve())
            if any(fnmatch.fnmatch(full, e) or fnmatch.fnmatch(path.name, e)
                   for e in excludes or []):
                continue
            found.setdefault(full, Path(full))
    return [found[k] for k in sorted(found)]


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def transcript_dict(t: Transcript) -> dict:
    return asdict(t)
