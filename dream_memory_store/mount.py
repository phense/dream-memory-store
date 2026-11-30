"""Mount notes: how a session learns where its memory stores are.

In Managed Agents a short description of each mounted store (name, mount path, access,
description, instructions) is added to the system prompt. Locally, ``mount_note`` builds
the same text, and ``claude_session_start`` wraps it for a Claude Code SessionStart hook so
every session starts with it. Codex and Antigravity read the same text from their
instruction files (``dms mount-note >> AGENTS.md``) or their own session hooks.

Instructions are capped at 4,096 characters, as in Managed Agents. ``preload`` names a
small file in the store (for example ``_pinned.md``) whose text is placed in the
instructions; keep it short, because it reaches every session.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .store import MAX_INSTRUCTIONS, Stores


@dataclass
class Mount:
    store: str
    access: str = "read_only"  # read_only | read_write
    instructions: str = ""
    preload: str | None = None  # memory path whose text joins the instructions


LARGE_INDEX_BYTES = 20_000
READING_GUIDE = (
    "Memory stores are mounted for this session as directories of small linked Markdown files."
    " Read them with your file tools (Read, Glob, Grep). Each store's _index.md lists its files"
    " with one line each under '## <domain>' headings; in a big store it lists groups instead,"
    " each pointing to a group index (<group>/_index.md) that lists that group's files. Read a"
    " small index whole; for a large one (see its size below) Grep it and the store for your"
    " keywords instead. Then Read the matching files and follow their [[links]]. The files hold facts distilled from earlier"
    " sessions, with dates: re-check anything that matters before you act on it."
)


def index_line(mount_path: str | Path) -> str:
    """'  Index: _index.md, 412 entries, 127 KB (large: grep it)' for one store directory."""
    index = Path(mount_path) / "_index.md"
    if not index.exists():
        return "  Index: none yet"
    text = index.read_text(encoding="utf-8", errors="replace")
    entries = sum(1 for line in text.splitlines() if line.lstrip("-* ").startswith("[["))
    size = len(text.encode("utf-8"))
    hint = " (large: grep it, do not read it whole)" if size > LARGE_INDEX_BYTES else ""
    groups = [p for p in Path(mount_path).rglob("_index.md") if p != index]
    tiers = f", {len(groups)} group indexes" if groups else ""
    return f"  Index: _index.md, {entries} entries, {max(1, round(size / 1000))} KB{tiers}{hint}"


def _instructions(stores: Stores, mount: Mount, store: dict) -> str:
    text = mount.instructions.strip()
    if mount.preload:
        file = Path(store["mount_path"]) / mount.preload.lstrip("/")
        if file.exists():
            body = file.read_text(encoding="utf-8").strip()
            text = (text + "\n\n" if text else "") + body
    if len(text) > MAX_INSTRUCTIONS:
        text = text[:MAX_INSTRUCTIONS - 40].rstrip() + "\n[... cut at 4,096 characters ...]"
    return text


def mount_note(stores: Stores, mounts: list[Mount]) -> str:
    if len(mounts) > 8:
        raise ValueError("at most 8 memory stores per session")
    lines = [READING_GUIDE]
    for m in mounts:
        store = stores.get(m.store)
        access = "read-only" if m.access == "read_only" else "read-write"
        lines.append("")
        lines.append(f"- {store['name']}: {store['mount_path']}/ ({access})")
        if store["description"]:
            lines.append(f"  Description: {store['description']}")
        lines.append(index_line(store["mount_path"]))
        instructions = _instructions(stores, m, store)
        if instructions:
            lines.append("  Instructions:")
            lines.extend("    " + line for line in instructions.splitlines())
        if m.access == "read_only":
            lines.append("  Do not write to this directory; changes reach it only through"
                         " dreaming.")
    return "\n".join(lines)


def claude_session_start(stores: Stores, mounts: list[Mount]) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                              "additionalContext": mount_note(stores, mounts)}})


def claude_commit(stores: Stores, mounts: list[Mount], hook_input: str = "") -> str:
    """Stop / SessionEnd hook: what the session wrote to its read_write stores becomes one
    commit per store, attributed to the session. Read-only mounts are left alone."""
    try:
        event = json.loads(hook_input) if hook_input.strip() else {}
    except json.JSONDecodeError:
        event = {}
    session = str(event.get("session_id") or "unknown")
    actor = f"session:{session}"
    for m in mounts:
        if m.access != "read_write":
            continue
        stores.sync(m.store, actor=actor,
                    message=f"Written during session {session}"
                            f" ({event.get('hook_event_name', 'hook')}).")
    return json.dumps({"suppressOutput": True})


def claude_permissions(stores: Stores, mounts: list[Mount]) -> dict:
    """Settings snippet: read access to the mounts, and deny rules for read-only ones."""
    allow, deny, dirs = [], [], []
    for m in mounts:
        path = Path(stores.get(m.store)["mount_path"]).resolve().as_posix()
        dirs.append(path)
        allow.append(f"Read(/{path}/**)")  # covers Read, Glob and Grep
        if m.access == "read_only":
            deny += [f"Edit(/{path}/**)", f"Write(/{path}/**)"]
    return {"permissions": {"additionalDirectories": dirs, "allow": allow, "deny": deny}}
