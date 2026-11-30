"""Session sources. Each adapter finds sessions of one tool and loads them as Transcripts.

``discover(since)`` yields source references (usually file paths) changed since ``since``
(a POSIX timestamp or None); ``load(ref)`` returns the transcripts in that reference (one
for most tools, many for a ChatGPT or claude.ai export file).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..transcript import Transcript
from . import agentic_rag, agy, chatgpt, claude_ai, claude_code, codex, text


@dataclass(frozen=True)
class Adapter:
    name: str
    description: str
    discover: Callable[[float | None], Iterable[str]] | None
    load: Callable[[str], list[Transcript]]


ADAPTERS: dict[str, Adapter] = {
    a.name: a
    for a in (
        Adapter("claude-code", "Claude Code sessions (~/.claude/projects/*/*.jsonl)",
                claude_code.discover, claude_code.load),
        Adapter("codex", "OpenAI Codex CLI sessions (~/.codex/sessions/**/rollout-*.jsonl)",
                codex.discover, codex.load),
        Adapter("agy", "Google Antigravity CLI sessions (brain/*/.system_generated/logs)",
                agy.discover, agy.load),
        Adapter("chatgpt", "ChatGPT data export (conversations.json or the export .zip)",
                None, chatgpt.load),
        Adapter("claude-ai", "claude.ai data export (conversations.json or the export .zip)",
                None, claude_ai.load),
        Adapter("text", "Plain notes or logs (.md, .txt, .log), one file per session",
                None, text.load),
        Adapter("agentic-rag-spool", "agentic-rag uploader spool: transcript windows not yet"
                " uploaded (spool.sqlite)", None, agentic_rag.load_spool),
        Adapter("agentic-rag-docs", "agentic-rag documents exported as JSONL, grouped into"
                " note files per domain", None, agentic_rag.load_documents),
    )
}


def get(name: str) -> Adapter:
    try:
        return ADAPTERS[name]
    except KeyError:
        raise KeyError(f"unknown source {name!r}; known: {', '.join(ADAPTERS)}") from None
