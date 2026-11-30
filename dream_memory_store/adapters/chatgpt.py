"""ChatGPT data export: conversations.json (or the export .zip that contains it).

Each conversation is a tree of message nodes (``mapping``); the conversation as the user
last saw it is the path from ``current_node`` back to the root.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from ..transcript import Event, Thread, Transcript
from ._util import iso


def read_export(ref: str, member: str = "conversations.json"):
    path = Path(ref)
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            name = next((n for n in archive.namelist() if n.endswith(member)), None)
            if name is None:
                raise FileNotFoundError(f"{member} not found in {path}")
            return json.loads(archive.read(name))
    return json.loads(path.read_text(encoding="utf-8"))


def _parts_text(content: dict) -> str:
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if isinstance(parts, list):
        texts = []
        for part in parts:
            if isinstance(part, str):
                texts.append(part)
            elif isinstance(part, dict):
                texts.append(part.get("text") or ("[image]" if "asset_pointer" in part else ""))
        return "\n".join(t for t in texts if t)
    for key in ("text", "result"):
        if isinstance(content.get(key), str):
            return content[key]
    return ""


def _path(mapping: dict, current: str | None) -> list[dict]:
    if not current or current not in mapping:
        # no current node: follow first children from the root
        roots = [k for k, v in mapping.items() if not v.get("parent")]
        node, nodes = (roots[0] if roots else None), []
        while node:
            nodes.append(mapping[node])
            children = mapping[node].get("children") or []
            node = children[0] if children else None
        return nodes
    nodes, node = [], current
    while node and node in mapping:
        nodes.append(mapping[node])
        node = mapping[node].get("parent")
    return list(reversed(nodes))


def load(ref: str) -> list[Transcript]:
    data = read_export(ref)
    conversations = data if isinstance(data, list) else [data]
    out = []
    for conv in conversations:
        if not isinstance(conv, dict):
            continue
        thread = Thread(id="primary", agent="chatgpt", primary=True)
        model = ""
        for node in _path(conv.get("mapping") or {}, conv.get("current_node")):
            msg = node.get("message") or {}
            role = (msg.get("author") or {}).get("role")
            if (msg.get("metadata") or {}).get("is_visually_hidden_from_conversation"):
                continue
            text = _parts_text(msg.get("content") or {}).strip()
            model = str((msg.get("metadata") or {}).get("model_slug") or model)
            if not text:
                continue
            if role == "user":
                thread.events.append(Event("user", text=text))
            elif role == "assistant":
                thread.events.append(Event("agent", text=text))
            elif role == "tool":
                name = (msg.get("author") or {}).get("name") or "tool"
                thread.events.append(Event("tool_result", name=str(name), text=text))
        conv_id = str(conv.get("conversation_id") or conv.get("id") or "")
        t = Transcript(
            source="chatgpt", external_id=conv_id, title=str(conv.get("title") or ""),
            agent="chatgpt", model=model, origin=f"{ref}#{conv_id}",
            created_at=iso(conv.get("create_time")), updated_at=iso(conv.get("update_time")),
            threads=[thread],
        )
        if conv_id and not t.is_empty:
            out.append(t)
    return out
