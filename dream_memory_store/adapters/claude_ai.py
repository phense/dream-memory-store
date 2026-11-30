"""claude.ai data export: conversations.json with ``chat_messages`` per conversation."""

from __future__ import annotations

from ..transcript import Event, Thread, Transcript
from ._util import iso
from .chatgpt import read_export


def _message_events(msg: dict) -> list[Event]:
    sender = msg.get("sender")
    events: list[Event] = []
    content = msg.get("content")
    if isinstance(content, list) and content:
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text" and (block.get("text") or "").strip():
                events.append(Event("user" if sender == "human" else "agent", text=block["text"]))
            elif btype == "tool_use":
                fields = block.get("input")
                events.append(Event("tool_call", name=str(block.get("name") or "tool"),
                                    fields=fields if isinstance(fields, dict) else {"input": fields},
                                    ref=str(block.get("id") or "")))
            elif btype == "tool_result":
                parts = block.get("content")
                text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)) \
                    if isinstance(parts, list) else str(parts or "")
                events.append(Event("tool_result", name=str(block.get("name") or "tool"),
                                    text=text, is_error=bool(block.get("is_error"))))
    elif (msg.get("text") or "").strip():
        events.append(Event("user" if sender == "human" else "agent", text=msg["text"]))
    for attachment in msg.get("attachments") or []:
        if isinstance(attachment, dict) and attachment.get("extracted_content"):
            events.append(Event("event", name="attachment",
                                text=f"{attachment.get('file_name', '')}: "
                                     f"{attachment['extracted_content'][:2000]}"))
    return events


def load(ref: str) -> list[Transcript]:
    data = read_export(ref)
    out = []
    for conv in data if isinstance(data, list) else [data]:
        if not isinstance(conv, dict):
            continue
        thread = Thread(id="primary", agent="claude.ai", primary=True)
        for msg in conv.get("chat_messages") or []:
            if isinstance(msg, dict):
                thread.events.extend(_message_events(msg))
        conv_id = str(conv.get("uuid") or "")
        t = Transcript(
            source="claude-ai", external_id=conv_id, title=str(conv.get("name") or ""),
            agent="claude.ai", origin=f"{ref}#{conv_id}", created_at=iso(conv.get("created_at")),
            updated_at=iso(conv.get("updated_at")), threads=[thread],
        )
        if conv_id and not t.is_empty:
            out.append(t)
    return out
