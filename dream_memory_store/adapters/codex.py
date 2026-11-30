"""OpenAI Codex CLI sessions: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

from ..transcript import Event, Thread, Transcript
from ._util import blocks_text, changed_since, iso, jsonl, mtime_iso

ROOT = Path.home() / ".codex" / "sessions"
_INJECTED = ("<environment_context>", "<user_instructions>", "# AGENTS.md", "<permissions")


def discover(since: float | None = None):
    return changed_since(sorted(ROOT.glob("**/rollout-*.jsonl")), since)


def _args(value):
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {"input": value}
        except json.JSONDecodeError:
            return {"input": value}
    return value if isinstance(value, dict) else {"input": value}


def load(ref: str) -> list[Transcript]:
    path = Path(ref)
    thread = Thread(id="primary", agent="codex", primary=True)
    session_id, project, model, first, last = path.stem, "", "", "", ""
    for ev in jsonl(path):
        stamp = ev.get("timestamp")
        if stamp:
            first = first or iso(stamp)
            last = iso(stamp)
        kind, payload = ev.get("type"), ev.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        if kind == "session_meta":
            session_id = str(payload.get("id") or payload.get("session_id") or session_id)
            project = str(payload.get("cwd") or project)
            continue
        if kind == "turn_context":
            project = str(payload.get("cwd") or project)
            model = str(payload.get("model") or model)
            continue
        if kind == "event_msg" and payload.get("type") == "thread_settings_applied":
            model = str((payload.get("thread_settings") or {}).get("model") or model)
            continue
        if kind != "response_item":
            continue
        ptype = payload.get("type")
        if ptype == "message":
            role = payload.get("role")
            text = blocks_text(payload.get("content")).strip()
            if not text or role not in ("user", "assistant"):
                continue
            if role == "user" and text.startswith(_INJECTED):
                continue
            thread.events.append(Event("user" if role == "user" else "agent", text=text))
        elif ptype in ("function_call", "custom_tool_call", "local_shell_call"):
            thread.events.append(Event(
                "tool_call", name=str(payload.get("name") or ptype),
                fields=_args(payload.get("arguments", payload.get("input", payload.get("action")))),
                ref=str(payload.get("call_id") or "")))
        elif ptype in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
            output = payload.get("output")
            if isinstance(output, str):
                try:
                    decoded = json.loads(output)
                    output = decoded.get("output", output) if isinstance(decoded, dict) else output
                except json.JSONDecodeError:
                    pass
            thread.events.append(Event(
                "tool_result", text=blocks_text(output), ref=str(payload.get("call_id") or "")))
    t = Transcript(
        source="codex", external_id=session_id, agent="codex", model=model, project=project,
        origin=str(path), created_at=first or mtime_iso(path), updated_at=last or mtime_iso(path),
        threads=[thread],
    )
    first_user = next((e.text for e in thread.events if e.kind == "user"), "")
    t.title = " ".join(first_user.split())[:80]
    return [] if t.is_empty else [t]
