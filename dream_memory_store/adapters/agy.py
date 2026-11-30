"""Google Antigravity CLI (agy) sessions.

Each conversation writes trajectory steps to
``~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript_full.jsonl``:
one JSON object per step with ``step_index``, ``source``, ``type`` (USER_INPUT,
PLANNER_RESPONSE, tool steps ...), ``created_at`` and ``content`` or ``tool_calls``. The
format is product-internal, so unknown fields are ignored (same approach as agentic-rag).
"""

from __future__ import annotations

import re
from pathlib import Path

from ..transcript import Event, Thread, Transcript
from ._util import changed_since, iso, jsonl, mtime_iso

ROOT = Path.home() / ".gemini" / "antigravity-cli" / "brain"
_REQUEST = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
_DROP = re.compile(r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE)>.*?</\1>", re.S)


def discover(since: float | None = None):
    return changed_since(sorted(ROOT.glob("*/.system_generated/logs/transcript_full.jsonl")), since)


def load(ref: str) -> list[Transcript]:
    path = Path(ref)
    conversation = path.parents[2].name if len(path.parents) > 2 else path.stem
    thread = Thread(id="primary", agent="antigravity", primary=True)
    first = last = model = ""
    for step in jsonl(path):
        if not isinstance(step.get("step_index"), int) or not isinstance(step.get("type"), str):
            continue
        stamp = step.get("created_at")
        if stamp:
            first = first or iso(stamp)
            last = iso(stamp)
        model = str(step.get("model") or model)
        stype, content = step["type"], step.get("content")
        content = content if isinstance(content, str) else ""
        if stype == "USER_INPUT":
            match = _REQUEST.search(content)
            text = _DROP.sub("", match.group(1) if match else content).strip()
            if text:
                thread.events.append(Event("user", text=text))
        elif stype == "PLANNER_RESPONSE":
            if content.strip():
                thread.events.append(Event("agent", text=content))
            for call in step.get("tool_calls") or []:
                if isinstance(call, dict):
                    args = call.get("args") or call.get("arguments") or call.get("input")
                    thread.events.append(Event(
                        "tool_call", name=str(call.get("name") or "tool"),
                        fields=args if isinstance(args, dict) else {"input": args},
                        ref=str(call.get("id") or "")))
        elif content.strip() and step.get("source") != "SYSTEM":
            thread.events.append(Event("tool_result", name=stype.lower(), text=content))
    t = Transcript(
        source="agy", external_id=conversation, agent="antigravity", model=model,
        origin=str(path), created_at=first or mtime_iso(path), updated_at=last or mtime_iso(path),
        threads=[thread],
    )
    first_user = next((e.text for e in thread.events if e.kind == "user"), "")
    t.title = " ".join(first_user.split())[:80]
    return [] if t.is_empty else [t]
