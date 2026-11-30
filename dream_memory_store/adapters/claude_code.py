"""Claude Code sessions: one JSONL file per session under ~/.claude/projects/<project>/."""

from __future__ import annotations

import re
from pathlib import Path

from ..transcript import Event, Thread, Transcript
from ._util import blocks_text, changed_since, iso, jsonl, mtime_iso

ROOT = Path.home() / ".claude" / "projects"
_NOISE = re.compile(
    r"<(system-reminder|local-command-stdout|local-command-caveat|command-message)>.*?</\1>", re.S
)


def discover(since: float | None = None):
    return changed_since(sorted(ROOT.glob("*/*.jsonl")), since)


def _clean(text: str) -> str:
    return _NOISE.sub("", text).strip()


def load(ref: str) -> list[Transcript]:
    path = Path(ref)
    primary = Thread(id="primary", agent="claude-code", primary=True)
    side: dict[str, Thread] = {}
    title = model = project = first = last = ""
    session_id = path.stem
    for ev in jsonl(path):
        kind = ev.get("type")
        stamp = ev.get("timestamp")
        if stamp:
            first = first or iso(stamp)
            last = iso(stamp)
        if kind in ("custom-title", "summary") and (ev.get("customTitle") or ev.get("summary")):
            title = str(ev.get("customTitle") or ev.get("summary"))
            continue
        if kind not in ("user", "assistant"):
            continue
        project = project or str(ev.get("cwd") or "")
        session_id = str(ev.get("sessionId") or session_id)
        thread = primary
        if ev.get("isSidechain"):
            key = str(ev.get("agentId") or "sidechain")
            thread = side.setdefault(key, Thread(id=key, agent="subagent", primary=False))
        msg = ev.get("message") or {}
        content = msg.get("content")
        if kind == "assistant":
            model = str(msg.get("model") or model)
            for block in content if isinstance(content, list) else [content]:
                if isinstance(block, str) and block.strip():
                    thread.events.append(Event("agent", text=block))
                elif isinstance(block, dict):
                    btype = block.get("type")
                    if btype == "text" and block.get("text", "").strip():
                        thread.events.append(Event("agent", text=block["text"]))
                    elif btype == "tool_use":
                        thread.events.append(Event(
                            "tool_call", name=str(block.get("name") or ""),
                            fields=block.get("input") if isinstance(block.get("input"), dict)
                            else {"input": block.get("input")}, ref=str(block.get("id") or "")))
            continue
        if ev.get("isMeta"):
            continue
        if isinstance(content, str):
            text = _clean(content)
            if text:
                thread.events.append(Event("user", text=text))
            continue
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                thread.events.append(Event(
                    "tool_result", text=_clean(blocks_text(block.get("content"))),
                    ref=str(block.get("tool_use_id") or ""), is_error=bool(block.get("is_error"))))
            elif block.get("type") == "text":
                text = _clean(block.get("text") or "")
                if text:
                    thread.events.append(Event("user", text=text))
    t = Transcript(
        source="claude-code", external_id=session_id, title=title, agent="claude-code",
        model=model, project=project, origin=str(path), created_at=first or mtime_iso(path),
        updated_at=last or mtime_iso(path), threads=[primary, *side.values()],
    )
    return [] if t.is_empty else [t]
