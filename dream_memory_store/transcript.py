"""One session from any agent, and its plain-text transcript file.

Every adapter turns its source format (Claude Code, Codex, Antigravity, ChatGPT export,
claude.ai export, agentic-rag records, plain notes) into a :class:`Transcript`. ``render``
lays it out in the plain-text export format the cookbook's analyzer prompt describes:

    SESSION <id>: <title> (agent ...; created ...)
    NOTE ABOUT THIS FILE: ...
    === primary thread <id>: <agent> ===
    USER: / AGENT: / TOOL CALL <name>: / TOOL RESULT (<name>): / EVENT <type>: blocks

Two deliberate differences from the cookbook's ``render_text``: long tool results and long
messages are cut to a head and a tail (local sessions carry megabytes of tool output that
cost tokens and rarely carry facts), and obvious secrets are masked before anything is
written to disk.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_TEXT_LABEL = re.compile(
    r"(SESSION |NOTE ABOUT THIS FILE:|=== |USER:|AGENT:|TOOL CALL |TOOL RESULT \(|THREAD MESSAGE |EVENT )"
)
_INDENTED_LABEL = re.compile(r" " + _TEXT_LABEL.pattern)
INDENTED_LINE_NOTE = (
    "NOTE ABOUT THIS FILE: A line indented by one space that starts like a label is part of the"
    " text above it, not a label."
)
_JSON_LINE_BREAKS = {0x85: "\\u0085", 0x2028: "\\u2028", 0x2029: "\\u2029"}

# Values that look like credentials. The analyzer prompt already forbids copying secrets;
# masking them here keeps them out of the rendered files as well.
_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\b(sk-(?:ant|proj|live|test)?-?[A-Za-z0-9_\-]{20,})"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    re.compile(r"\b(xox[abprs]-[A-Za-z0-9\-]{10,})"),
    re.compile(r"\b(AKIA[0-9A-Z]{16})\b"),
    re.compile(r"\b(eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})"),
    re.compile(
        r"(?i)((?:password|passwort|kennwort|passwd|secret|token|api[_-]?key|client[_-]?secret)"
        r"[\"']?\s*[:=]\s*[\"']?)([^\s\"',;]{6,})"
    ),
]


def scrub(text: str) -> str:
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 2:
            text = pattern.sub(lambda m: m.group(1) + "[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text


@dataclass
class Event:
    kind: str  # user | agent | tool_call | tool_result | thread_sent | thread_received | event
    text: str = ""
    name: str = ""  # tool name, other agent, or event type
    fields: dict | None = None  # tool call input
    ref: str | None = None  # tool call id, to label its result
    is_error: bool = False


@dataclass
class Thread:
    id: str = "primary"
    agent: str = "agent"
    primary: bool = True
    events: list[Event] = field(default_factory=list)


@dataclass
class Transcript:
    source: str
    external_id: str
    title: str = ""
    agent: str = ""
    model: str = ""
    project: str = ""
    origin: str = ""  # file or record the transcript came from
    created_at: str = ""
    updated_at: str = ""
    threads: list[Thread] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    raw_text: str | None = None  # plain notes are kept as they are, not as events
    verbatim: bool = False  # raw_text already is a transcript file in this format: keep it whole
    metadata: dict = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        if self.raw_text is not None:
            return not self.raw_text.strip()
        return not any(t.events for t in self.threads)


@dataclass
class Limits:
    tool_result_chars: int = 3000
    tool_call_chars: int = 2000
    message_chars: int = 12000


def _compact_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).translate(
        _JSON_LINE_BREAKS
    )


def _one_line(value) -> str:
    return " ".join(str(value).split())


def _cut(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    head = int(limit * 0.7)
    tail = limit - head
    dropped = len(text) - head - tail
    return f"{text[:head]}\n[... {dropped} characters left out ...]\n{text[-tail:]}"


def _body(text: str) -> str:
    return "\n".join(
        " " + line if _TEXT_LABEL.match(line) else line for line in (text.splitlines() or [""])
    )


def _fields_text(fields) -> str:
    if isinstance(fields, dict):
        return "\n".join(
            f"{k}:\n{v}" if isinstance(v, str) and "\n" in v
            else f"{k}: {v if isinstance(v, str) else _compact_json(v)}"
            for k, v in fields.items()
        )
    if fields is None:
        return ""
    return fields if isinstance(fields, str) else _compact_json(fields)


def render(t: Transcript, session_id: str, limits: Limits | None = None) -> str:
    """The transcript file's text."""
    limits = limits or Limits()
    if t.verbatim and t.raw_text is not None:
        return scrub(t.raw_text).rstrip("\n") + "\n"
    about = "; ".join(
        f"{label} {value}"
        for label, value in (
            ("agent", t.agent),
            ("model", t.model),
            ("source", t.source),
            ("project", t.project),
            ("created", t.created_at),
            ("updated", t.updated_at if t.updated_at != t.created_at else ""),
        )
        if value
    )
    title = _one_line(t.title or "")
    out = [f"SESSION {session_id}: {title}".rstrip() + (f" ({_one_line(about)})" if about else "")]
    for note in t.notes:
        out.append(f"NOTE ABOUT THIS FILE: {_one_line(note)}")
    if t.raw_text is not None:
        out.append(_body(scrub(t.raw_text)))
    for thread in t.threads if t.raw_text is None else []:
        header = "primary thread" if thread.primary else "sub-thread"
        tid = "" if thread.id in ("", "primary") else f" {_one_line(thread.id)}"
        out.append(f"=== {header}{tid}: {_one_line(thread.agent or 'agent')} ===")
        names: dict[str, str] = {}
        for ev in thread.events:
            if ev.kind == "user":
                out.append("USER:\n" + _body(scrub(_cut(ev.text, limits.message_chars))))
            elif ev.kind == "agent":
                out.append("AGENT:\n" + _body(scrub(_cut(ev.text, limits.message_chars))))
            elif ev.kind == "tool_call":
                name = _one_line(ev.name) or "unknown tool"
                if ev.ref:
                    names[ev.ref] = name
                body = _cut(_fields_text(ev.fields if ev.fields is not None else ev.text),
                            limits.tool_call_chars)
                out.append(f"TOOL CALL {name}:\n" + _body(scrub(body)))
            elif ev.kind == "tool_result":
                name = names.get(ev.ref or "", _one_line(ev.name) or "unknown tool")
                flag = " [error]" if ev.is_error else ""
                out.append(f"TOOL RESULT ({name}){flag}:\n"
                           + _body(scrub(_cut(ev.text, limits.tool_result_chars))))
            elif ev.kind == "thread_sent":
                out.append(f"THREAD MESSAGE SENT to {_one_line(ev.name)}:\n"
                           + _body(scrub(_cut(ev.text, limits.message_chars))))
            elif ev.kind == "thread_received":
                out.append(f"THREAD MESSAGE RECEIVED from {_one_line(ev.name)}:\n"
                           + _body(scrub(_cut(ev.text, limits.message_chars))))
            else:
                detail = scrub(_one_line(_cut(ev.text, limits.tool_call_chars)))
                out.append(f"EVENT {_one_line(ev.name or ev.kind)}: {detail}".rstrip(": "))
    text = "\n\n".join(out) + "\n"
    if any(_INDENTED_LABEL.match(line) for line in text.splitlines()):
        out.insert(1, INDENTED_LINE_NOTE)
        text = "\n\n".join(out) + "\n"
    return text
