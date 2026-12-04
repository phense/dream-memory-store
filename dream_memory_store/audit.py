"""Audit a memory store: secrets, dead ``[[links]]``, contact details and fixed files.

A dream writes text distilled from untrusted transcripts, so after every dream (and in
``dms doctor``) the store is checked without any model call:

- **secrets**: lines that look like a credential (private keys, cloud and API tokens, and
  ``password: <value>`` style assignments whose value is not a placeholder). The report names
  file, line and kind, never the value.
- **dead links**: ``[[target]]`` links that match no file in the store, by relative path or
  by file name (as Obsidian resolves them). Links inside code are ignored.
- **contacts**: how many distinct e-mail addresses and phone numbers the store holds; a
  number to watch, not a finding.
- **conflicts**: lines the organizer marked ``CONFLICT`` because two sources disagree and
  it could not tell which is right; ``conflicts`` lists them for a person to settle.
- **protected**: files that must exist (the preloaded files of the mounts); a missing one
  is reported.

``diff`` marks the findings a dream added by comparing with the audit taken before it ran.
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_LISTED = 100

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
]
ASSIGNMENT = re.compile(
    r"(?i)\b(?:password|passwort|kennwort|passwd|pwd|secret|client[_-]?secret|api[_-]?key"
    r"|access[_-]?key|token)\b[\"'`]?\s*[:=]\s*[\"'`]?(?P<value>[^\s\"'`,;)]{8,})")
PLACEHOLDER = re.compile(
    r"^(?:\$|<|\{|%|\[\[|\*{3}|x{4}|\.\.\.|…|env[:/]|~|https?:)|\.\.\.|…|\.env\b|/"
    r"|^(?:none|null|true|false|redacted|changeme|example)$", re.I)
PURE_WORD = re.compile(r"^[A-Za-zÄÖÜäöüß_-]+[.:]?$")
WORDS = re.compile(r"^[A-Za-z]+\d*[a-z]*(?:[-_][A-Za-z][a-z]+)+[.:]?$")  # "Argon2id-Hash"

CONFLICT = re.compile(r"\bCONFLICT\b")
LINK = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
INLINE_CODE = re.compile(r"`[^`\n]*`")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE = re.compile(r"(?<![\w.+/-])(?:\+|00)[1-9][\d \t/().-]{6,18}\d(?![\w.])"
                   r"|(?<![\w.+/-])0\d{2,5}[ /-]\d{3,}(?:[ -]\d{1,5})?(?![\w./-])")


def secret_kinds(line: str) -> list[str]:
    """The kinds of credential a line seems to hold (empty for a clean line)."""
    kinds = [kind for kind, pattern in SECRET_PATTERNS if pattern.search(line)]
    for m in ASSIGNMENT.finditer(line):
        value = m.group("value")
        if PLACEHOLDER.search(value) or PURE_WORD.match(value) or WORDS.match(value):
            continue
        if "credential assignment" not in kinds:
            kinds.append("credential assignment")
    return kinds


def _lines_outside_code(text: str):
    """(line number, line without inline code) for every line outside fenced code blocks."""
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced:
            yield number, INLINE_CODE.sub("", line)


def _targets(mount: Path) -> tuple[set[str], set[str]]:
    """Lower-cased link targets that exist: relative paths (with and without ``.md``) and
    file names."""
    paths, names = set(), set()
    for file in mount.rglob("*"):
        if not file.is_file() or ".git" in file.relative_to(mount).parts:
            continue
        rel = file.relative_to(mount).as_posix().lower()
        paths.add(rel)
        names.add(file.name.lower())
        if rel.endswith(".md"):
            paths.add(rel[:-3])
            names.add(file.stem.lower())
    return paths, names


def link_ok(target: str, paths: set[str], names: set[str]) -> bool:
    t = target.strip().strip("/").lower()
    if not t:
        return True
    return t in paths or t.rsplit("/", 1)[-1] in names or t.removesuffix(".md") in paths


def conflicts(mount: str | Path) -> list[dict]:
    """Every line outside code that contains ``CONFLICT``: ``{"path", "line", "text"}``,
    in path order, the text cut to 500 characters."""
    mount = Path(mount)
    found = []
    for file in sorted(mount.rglob("*.md")) if mount.exists() else []:
        if ".git" in file.relative_to(mount).parts:
            continue
        rel = "/" + file.relative_to(mount).as_posix()
        text = file.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        for number, line in _lines_outside_code(text):
            if CONFLICT.search(line):
                found.append({"path": rel, "line": number,
                              "text": lines[number - 1].strip()[:500]})
    return found


def audit_store(mount: str | Path, protected: list[str] | tuple = ()) -> dict:
    """Audit every Markdown file under ``mount``; see the module docstring."""
    mount = Path(mount)
    paths, names = _targets(mount) if mount.exists() else (set(), set())
    secrets, dead, emails, phones = [], [], set(), set()
    files = 0
    for file in sorted(mount.rglob("*.md")) if mount.exists() else []:
        if ".git" in file.relative_to(mount).parts:
            continue
        files += 1
        rel = "/" + file.relative_to(mount).as_posix()
        text = file.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            for kind in secret_kinds(line):
                secrets.append({"path": rel, "line": number, "kind": kind})
            emails.update(e.lower() for e in EMAIL.findall(line))
            phones.update(re.sub(r"\D", "", p) for p in PHONE.findall(line))
        for number, line in _lines_outside_code(text):
            for target in LINK.findall(line):
                if not link_ok(target, paths, names):
                    dead.append({"path": rel, "line": number, "target": target.strip()})
    missing = [p for p in protected if not (mount / p.lstrip("/")).is_file()]
    open_conflicts = len(conflicts(mount))
    return {
        "files": files,
        "secrets_count": len(secrets), "secrets": secrets[:MAX_LISTED],
        "dead_links_count": len(dead), "dead_links": dead[:MAX_LISTED],
        "contacts": {"emails": len(emails), "phones": len(phones)},
        "conflicts_count": open_conflicts,
        "protected_missing": missing,
    }


def diff(before: dict | None, after: dict) -> dict:
    """``after`` with ``new`` set on each secret and dead link that ``before`` did not have,
    and ``new_secrets`` / ``new_dead_links`` counts. Matching ignores line numbers."""
    if before is None:
        return after
    old_secrets = {(s["path"], s["kind"]) for s in before.get("secrets", [])}
    old_links = {(d["path"], d["target"].lower()) for d in before.get("dead_links", [])}
    for s in after["secrets"]:
        s["new"] = (s["path"], s["kind"]) not in old_secrets
    for d in after["dead_links"]:
        d["new"] = (d["path"], d["target"].lower()) not in old_links
    after["new_secrets"] = sum(s["new"] for s in after["secrets"])
    after["new_dead_links"] = sum(d["new"] for d in after["dead_links"])
    after["contacts_before"] = before.get("contacts")
    return after


def summary(result: dict, slug: str = "<store>") -> str:
    """One line for ``dms doctor``."""
    parts = []
    if result["secrets_count"]:
        first = result["secrets"][0]
        parts.append(f"{result['secrets_count']} possible secret(s), first {first['path']}:"
                     f"{first['line']} ({first['kind']})")
    if result["dead_links_count"]:
        first = result["dead_links"][0]
        parts.append(f"{result['dead_links_count']} dead [[link(s)]], first {first['path']}:"
                     f"{first['line']} [[{first['target']}]]")
    if result["protected_missing"]:
        parts.append("missing fixed file(s): " + ", ".join(result["protected_missing"]))
    c = result["contacts"]
    parts.append(f"{c['emails']} e-mail address(es), {c['phones']} phone number(s)")
    if result.get("conflicts_count"):
        parts.append(f"{result['conflicts_count']} open CONFLICT line(s) (dms conflicts {slug})")
    return "; ".join(parts)
