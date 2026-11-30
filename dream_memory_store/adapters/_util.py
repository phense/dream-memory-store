from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path


def jsonl(path: Path) -> Iterator[dict]:
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                yield value


def iso(value) -> str:
    """ISO 8601 UTC from an epoch number or an ISO string; '' when unknown."""
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1e12 else value
        return datetime.fromtimestamp(seconds, UTC).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z")
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def mtime_iso(path: Path) -> str:
    return iso(path.stat().st_mtime)


def changed_since(paths, since: float | None) -> Iterator[str]:
    for path in paths:
        try:
            if since is None or path.stat().st_mtime >= since:
                yield str(path)
        except OSError:
            continue


def blocks_text(content) -> str:
    """Text of a message content: string, block, or list of blocks."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    if not isinstance(content, list):
        return json.dumps(content, ensure_ascii=False, default=str)
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            kind = block.get("type")
            if isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif kind in ("image", "input_image", "image_url"):
                parts.append("[image]")
            elif kind == "tool_result" or "content" in block:
                parts.append(blocks_text(block.get("content")))
            else:
                parts.append(json.dumps(block, ensure_ascii=False, default=str))
    return "\n".join(p for p in parts if p)
