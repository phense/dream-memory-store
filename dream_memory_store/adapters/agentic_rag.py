"""agentic-rag as a source: its uploader spool and its document store.

- ``load_spool(path)``: the local uploader's ``spool.sqlite``. Transcript windows still
  waiting for upload (``outbox`` rows of kind ``window``) are grouped per session, so work
  that never reached the server is not lost. Compaction handoffs (``checkpoint`` rows) are
  added to their session as notes.
- ``load_documents(ref)``: a JSONL export of the ``documents`` table, one object per line.
  Documents are grouped per domain in creation order into note files of about ``chunk_kb``
  kilobytes; each file is one input session for a dream. ``ref`` is
  ``<file>.jsonl[?domain=<d>&chunk_kb=<n>]``.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..transcript import Event, Thread, Transcript
from ._util import iso, jsonl

_ROLE_PREFIX = ("[assistant] ", "[user] ", "[tool] ", "[tool_result] ")


def _as_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def load_spool(ref: str) -> list[Transcript]:
    conn = sqlite3.connect(f"file:{ref}?mode=ro", uri=True)
    rows = conn.execute(
        "select session, kind, payload, created from outbox where kind in ('window','checkpoint')"
        " and state in ('pending','blocked','failed','error') order by created"
    ).fetchall()
    conn.close()
    sessions: dict[str, Transcript] = {}
    for session, kind, payload, created in rows:
        data = _as_dict(payload)
        t = sessions.get(session)
        if t is None:
            t = sessions[session] = Transcript(
                source="agentic-rag-spool", external_id=session, agent="claude-code",
                project=str(data.get("project") or ""), origin=f"{ref}#{session}",
                created_at=iso(created), threads=[Thread(id="primary", agent="claude-code")],
                notes=["Assembled from agentic-rag transcript windows that were never uploaded;"
                       " windows can overlap and parts of the session may be missing."],
            )
        t.updated_at = iso(created)
        if kind == "checkpoint":
            handoff = data.get("handoff")
            if isinstance(handoff, str) and handoff.strip():
                t.threads[0].events.append(Event("event", name="compaction handoff", text=handoff))
            continue
        window = _as_dict(data.get("window"))
        for ev in window.get("events") or []:
            if not isinstance(ev, dict) or not str(ev.get("text") or "").strip():
                continue
            text = str(ev["text"])
            for prefix in _ROLE_PREFIX:
                if text.startswith(prefix):
                    text = text[len(prefix):]
                    break
            role = ev.get("role")
            kind_ = "user" if role == "user" else "agent" if role == "assistant" else "tool_result"
            t.threads[0].events.append(Event(kind_, text=text, name=str(role or "")))
    return [t for t in sessions.values() if not t.is_empty]


def _doc_block(doc: dict) -> str:
    meta = " | ".join(
        f"{k}: {doc[k2]}"
        for k, k2 in (("slug", "slug"), ("type", "dtype"), ("created", "created_at"),
                      ("updated", "updated_at"), ("verified", "verified_at"),
                      ("status", "status"), ("scope", "project_scope"))
        if doc.get(k2)
    )
    return f"## {doc.get('title') or doc.get('slug')}\n{meta}\n\n{(doc.get('body') or '').strip()}\n"


def load_documents(ref: str) -> list[Transcript]:
    parts = urlsplit(ref)
    params = parse_qs(parts.query)
    path = Path(parts.path)
    domain_filter = params.get("domain", [None])[0]
    chunk = int(params.get("chunk_kb", ["48"])[0]) * 1024
    by_domain: dict[str, list[dict]] = {}
    for doc in jsonl(path):
        if doc.get("status", "active") != "active":
            continue
        domain = str(doc.get("domain") or "general")
        if domain_filter and domain != domain_filter:
            continue
        by_domain.setdefault(domain, []).append(doc)
    out = []
    for domain, docs in by_domain.items():
        docs.sort(key=lambda d: (str(d.get("created_at") or ""), str(d.get("slug") or "")))
        batch: list[dict] = []
        size = 0

        def flush():
            if not batch:
                return
            slugs = ",".join(str(d.get("slug")) for d in batch)
            digest = hashlib.sha256(slugs.encode()).hexdigest()[:10]
            index = len([t for t in out if t.metadata.get("domain") == domain]) + 1
            first, last = batch[0], batch[-1]
            out.append(Transcript(
                source="agentic-rag-docs", external_id=f"{domain}-{index:04d}-{digest}",
                title=f"agentic-rag {domain} documents {index} ({len(batch)} entries)",
                agent="agentic-rag", origin=f"{path}#{domain}:{index}",
                created_at=iso(first.get("created_at")), updated_at=iso(last.get("updated_at")),
                raw_text="\n".join(_doc_block(d) for d in batch),
                notes=[
                    "This file is not a session transcript: it holds knowledge entries exported"
                    " from the earlier memory system (agentic-rag), domain " + domain + ", in"
                    " creation order. Each entry starts with a '## ' title line followed by its"
                    " slug, type and dates. Entries were written by agents from their sessions;"
                    " treat them as dated claims, the way you treat a transcript.",
                ],
                metadata={"domain": domain, "entries": len(batch)},
            ))

        for doc in docs:
            block_size = len(_doc_block(doc).encode())
            if batch and size + block_size > chunk:
                flush()
                batch, size = [], 0
            batch.append(doc)
            size += block_size
        flush()
    return out
