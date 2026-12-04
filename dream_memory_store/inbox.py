"""Store inboxes: notes that automation or other agents drop into ``DMS_HOME/inbox/<store>/``.

A note is one Markdown file. Optional frontmatter decides what happens to it:

- **plain note** (no frontmatter, or no ``action``, or ``action: note``): imported as a ``text``
  session and dreamed into the store in place, with a generic inbox instruction plus the
  store's own ``DMS_HOME/instructions/<slug>.inbox.md``. This is the behaviour notes always had.
- ``action: remove`` with ``targets`` (memory files) and a ``reason``: the targets are deleted
  without a model, their lines in ``_index.md`` files go too, and links left pointing at them
  are reported. The store's git history is tagged ``pre-inbox/<time>-<note>`` first and each
  deletion commit carries the reason; the result's ``undo_steps`` bring a file back (lifting
  and restoring the store's write protection when it has one).
- ``action: correct`` with ``targets`` and a ``reason``; the body says what to change: each
  correction note is dreamed on its own, one dream per note, in place, with an instruction
  that limits the agent to the named files, and without the final organizer pass. Afterwards
  the files that note's dream changed are compared with that note's targets; anything else is
  reported as ``out_of_scope``. A correction whose dream changed none of its targets, or wrote
  a target back as a fixed file, is recorded ``not_applied`` and the run fails. When the
  note's dream is from an earlier run and did not complete (a killed run whose stale dream was
  canceled), later dreams may have written the store since: the note is recorded
  ``applied_unverified`` with the dream's restore point, without a diff. A dream that changed
  none of its targets after an earlier dream of the note began writing and did not complete
  (a resumed dream) is ``applied_unverified`` too, with the first such dream's restore point
  and the dreams in ``earlier_dreams``: they may have made the change.

Handled notes move to ``done/<YYYY-MM>/``; an action note gets ``<note>.result.json`` next to it
and a line in ``DMS_HOME/records/inbox-actions.jsonl``. A note name may be used again: a note
that comes after the earlier note under its name was filed (or whose text differs from the one
dreamed under that name) is a new note and gets its own dream, even when its text and mtime are
the same; only a note a stopped run dreamed but did not file is filed without a second dream. A
name already taken in ``done/`` or ``rejected/`` is filed as ``<name>-2.md``,
``<name>-3.md``, ... (the record's ``filed_as``), so nothing filed earlier is overwritten. A
note whose frontmatter is invalid, names a file the store never had or names a fixed file
(one that ``mounts.json`` preloads from the store, or a ``protect`` path) moves to
``rejected/`` with the reason, and changes nothing.
Files whose names start with ``_`` or ``.`` are not notes (drafts, switches).

Before a store's notes are read, its stale dreams (left ``running`` by a killed run) are
canceled and what is left of them runs, so their notes are not dreamed twice. While inbox
actions are disabled, a stale correction dream is only canceled, not resumed.

Kill switch: ``DMS_INBOX_ACTIONS_DISABLED=1`` or a file ``DMS_HOME/inbox/.actions-disabled``
leaves remove/correct notes untouched in the inbox; plain notes still go in.

The store's standing rules (``DMS_HOME/instructions/<slug>.md``) apply to every dream here, as
to any other dream of the store (see :mod:`dream_memory_store.instructions`).
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import adapters, ids
from .config import Paths
from .config import paths as get_paths
from .dream import DreamOptions, Dreams, preloaded_paths
from .instructions import inbox_instructions, store_rules
from .runner import run_agent
from .store import NotFound, StoreError
from .transcript import render

ACTIONS = ("note", "remove", "correct")
NOTE_ALIASES = {"": "note", "note": "note", "add": "note", "merge": "note"}

INBOX_BASE = (
    "The inputs are notes that automation or other agents dropped into this store's inbox, not"
    " agent sessions. Each note states its source and date and what it adds or corrects. Merge"
    " them into the existing memories on the same topic instead of adding near-duplicates; keep"
    " the source and date with each fact, and mark contradictions with earlier facts. When a note"
    " corrects existing memories (for example a path that moved or a fact that changed), change"
    " those memories in place so the stale claim is gone, rather than adding the correction next"
    " to it. Write in the language of the notes, keeping identifiers and numbers as they are."
)

CORRECTION = (
    "The inputs are correction requests, not agent sessions. Each one has frontmatter with"
    " `action: correct`, its target memory files (paths relative to the memory directory) and a"
    " reason; its body says what to change. Apply each request only to its target files, their"
    " lines in _index.md and their frontmatter description: change or remove exactly what the"
    " request names and keep everything else, including the rest of each fact line. Do not"
    " create new memory files and do not record the request itself as a fact. If a target file"
    " is missing or the request is unclear, change nothing and say so in your summary."
)

FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)


def actions_disabled(root: Path) -> bool:
    flag = os.environ.get("DMS_INBOX_ACTIONS_DISABLED", "").strip().lower()
    return flag in ("1", "true", "yes", "on") or (root / ".actions-disabled").exists()


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def frontmatter(text: str) -> tuple[dict, str]:
    """A small YAML subset: ``key: value``, ``key: [a, b]`` and ``key:`` followed by
    ``- item`` lines. Anything else in the block is ignored."""
    m = FRONT.match(text)
    if not m:
        return {}, text
    data: dict = {}
    key = None
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.match(r"\s*-\s+(.*)$", line)
        if item and key is not None:
            if not isinstance(data.get(key), list):
                data[key] = []
            data[key].append(_unquote(item.group(1)))
            continue
        kv = re.match(r"([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if not kv:
            continue
        key, value = kv.group(1).lower(), kv.group(2).strip()
        if value.startswith("[") and value.endswith("]") and not value.startswith("[["):
            data[key] = [_unquote(v) for v in value[1:-1].split(",") if v.strip()]
        elif value.startswith("[[") and value.endswith("]]") and "," in value:
            data[key] = [_unquote(v) for v in value[1:-1].split(",") if v.strip()]
        else:
            data[key] = _unquote(value)
    return data, text[m.end():]


def normalize_target(value: str) -> tuple[str | None, str | None]:
    """``(path, None)`` for a memory file path such as ``/group/page.md``, or ``(None, error)``.
    Accepts ``page``, ``page.md``, ``/group/page.md`` and ``[[group/page]]``."""
    raw = _unquote(value).strip().strip("[]").split("|")[0].strip()
    if not raw:
        return None, "empty target"
    if ".." in PurePosixPath(raw).parts or raw.startswith("~"):
        return None, f"target {value!r} lies outside the store"
    path = posixpath.normpath("/" + raw.lstrip("/"))
    if not path.endswith(".md"):
        path += ".md"
    if posixpath.basename(path).startswith("_"):
        return None, f"target {path} is a special file (_index.md, _pinned.md, ...)"
    return path, None


@dataclass
class Note:
    path: Path
    action: str = "note"
    targets: list[str] = field(default_factory=list)
    reason: str = ""
    errors: list[str] = field(default_factory=list)


def parse_note(path: Path) -> Note:
    text = path.read_text(encoding="utf-8", errors="replace")
    front, _ = frontmatter(text)
    raw = str(front.get("action", "")).strip().lower()
    note = Note(path=path, action=NOTE_ALIASES.get(raw, raw))
    if note.action == "note":
        return note
    if note.action not in ACTIONS:
        note.errors.append(f"unknown action {raw!r}; use remove or correct (or none)")
        return note
    targets = front.get("targets", front.get("target", []))
    if isinstance(targets, str):
        targets = [targets] if targets.strip() else []
    for t in targets:
        p, err = normalize_target(t)
        if err:
            note.errors.append(err)
        elif p not in note.targets:
            note.targets.append(p)
    if not targets:
        note.errors.append("no targets: name the memory files under `targets:`")
    note.reason = str(front.get("reason", "")).strip()
    if not note.reason:
        note.errors.append("no reason: say why under `reason:`")
    return note


def note_files(box: Path) -> list[Path]:
    if not box.is_dir():
        return []
    return sorted(p for p in box.glob("*.md") if p.is_file() and p.name[0] not in "_.")


def undo_steps(slug: str, tag: str | None, protected: bool) -> list[str]:
    """Commands that bring a removed file back from ``tag`` (``<file>`` stands for its path in
    the store). A protected store is made writable for the checkout and protected again."""
    if not tag:
        return []
    steps = [f"dms git {slug} -- checkout {tag} -- <file>", f"dms store sync {slug}"]
    if protected:
        steps = [f"dms store protect {slug} --writable", *steps, f"dms store protect {slug}"]
    return steps


def link_pattern(path: str) -> str:
    rel = path.lstrip("/").removesuffix(".md")
    names = {re.escape(rel), re.escape(posixpath.basename(rel))}
    return r"\[\[\s*(?:" + "|".join(sorted(names)) + r")(?:\.md)?\s*(?:\|[^\]]*)?\]\]"


class Inbox:
    def __init__(self, paths: Paths, runner=None, progress=print, model: str = "sonnet",
                 parallel: int = 3, protect: list[str] | None = None,
                 max_cost: float | None = None):
        self.paths = paths
        self.root = paths.home / "inbox"
        self.dreams = Dreams(paths, runner=runner if runner is not None else run_agent)
        self.stores = self.dreams.stores
        self.sessions = self.dreams.sessions
        self.progress = progress
        self.model = model
        self.parallel = parallel
        # memory paths no dream or note may change, as `--protect` gives them
        self.protect = ["/" + p.strip().lstrip("/") for p in protect or [] if p.strip().strip("/")]
        self.max_cost = max_cost  # one cost limit (USD, list price) for everything this runs
        self.spent = 0.0

    # --- reading --------------------------------------------------------------------------

    @staticmethod
    def _key(f: Path) -> str:
        # the text adapter keys a note by its resolved path, not by its text
        return hashlib.sha256(str(f.resolve()).encode()).hexdigest()[:24]

    def _session_id(self, f: Path) -> str | None:
        # an unchanged note (e.g. after a failed dream) is not listed in an import result, so
        # look it up by its key
        try:
            return self.sessions.get(self._key(f))["id"]
        except KeyError:
            return None

    def _holds_current_text(self, f: Path, session: dict) -> bool:
        """Whether ``session`` was imported from the note's text as it is now."""
        try:
            loaded = adapters.get("text").load(str(f))
        except OSError:
            return False
        if not loaded:
            return False
        text = render(loaded[0], session["id"])
        return hashlib.sha256(text.encode()).hexdigest() == session["digest"]

    @staticmethod
    def _filed_after(f: Path, session: dict) -> bool:
        """Whether ``done/`` holds a copy of ``f`` (same name or its ``-N`` variant, same bytes)
        filed after ``session`` was imported. Notes filed before filing released their session
        left it under the note's key; this tells such a note sent again apart from one that a
        stopped run dreamed and left behind."""
        done = f.parent / "done"
        if not done.is_dir():
            return False
        name = re.compile(re.escape(f.stem) + r"(?:-\d+)?" + re.escape(f.suffix) + r"\Z")
        try:
            imported = datetime.fromisoformat(session["imported_at"].replace("Z", "+00:00"))
            data = f.read_bytes()
            for month in done.iterdir():
                for c in month.iterdir() if month.is_dir() else ():
                    if (name.match(c.name) and c.is_file()  # ctime: when it was filed
                            and c.stat().st_ctime >= imported.timestamp()
                            and c.read_bytes() == data):
                        return True
        except (OSError, ValueError, KeyError):
            return False
        return False

    def _dreamed(self, f: Path, done: set[str]) -> str | None:
        """The session id when the note, with its current text, was already dreamed into the
        store but not filed away (a run that stopped in between); otherwise None. Filing
        releases the note's session (see ``_release``), so a note sent again after it was
        filed, even with the same text and mtime, is a new note."""
        sid = self._session_id(f)
        if not sid or sid not in done:
            return None
        session = self.sessions.get(sid)
        if self._holds_current_text(f, session) and not self._filed_after(f, session):
            return sid
        return None

    def _release(self, key: str, sid: str) -> None:
        """Re-key session ``sid`` so the note's key (its path) is free: the next note under
        that name is imported as a new session instead of updating one counted as done."""
        self.sessions.db.execute("update sessions set external_id=? where id=? and"
                                 " external_id=?", (f"{key}~{sid}", sid, key))

    def _release_reused_name(self, f: Path, done: set[str]) -> None:
        """A note under the name of a note already dreamed and filed (other text, or a filed
        copy with the same bytes) is a new note: free the name before the import."""
        sid = self._session_id(f)
        if not sid or sid not in done or self._dreamed(f, done):
            return
        self._release(self._key(f), sid)
        self.progress(f"{f.parent.name}: {f.name} reuses the name of a note dreamed before"
                      f" ({sid}); dreaming it as a new note")

    def fixed(self, store: dict) -> set[str]:
        """The store's fixed files: the paths ``mounts.json`` preloads from it and the
        ``protect`` paths. A dream writes them back when an agent changes them."""
        return set(self.protect) | set(preloaded_paths(self.paths, self.stores, store["id"]))

    def _check(self, store: dict, note: Note) -> list[str]:
        """Errors that stop an action note: the parse errors, then targets that are fixed
        files, then targets the store does not hold (a removal may name a file that is already
        gone, not one it never had)."""
        if note.errors or note.action == "note":
            return list(note.errors)
        if store.get("archived_at"):
            return [f"store {store['slug']} is archived"]
        errors = []
        fixed = self.fixed(store)
        for t in note.targets:
            if t in fixed:
                errors.append(f"target {t} is a fixed file of store {store['slug']} (preloaded"
                              " by mounts.json or protected); edit it by hand")
                continue
            try:
                self.stores.retrieve(store["id"], path=t)
                continue
            except NotFound:
                pass
            known = self.stores.db.execute(
                "select 1 from memories where store_id=? and path=?", (store["id"], t)).fetchone()
            if note.action == "correct" or not known:
                errors.append(f"target {t} is not a memory file of store {store['slug']}")
        return errors

    def inbox_text(self, store: dict) -> str:
        own = inbox_instructions(self.paths, store)
        return INBOX_BASE + ("\n\n" + own.text if own else "")

    def plan_store(self, slug: str) -> dict:
        """What ``run_store`` would do, without importing, dreaming or moving anything."""
        store = self.stores.get(slug)
        box = self.root / store["slug"]
        done = self.dreams.analyzed_sessions(store["id"])
        disabled = actions_disabled(self.root)
        rules, own = store_rules(self.paths, self.stores, store), inbox_instructions(
            self.paths, store)
        plan = {"store": store["slug"], "inbox": str(box), "actions_disabled": disabled,
                "store_rules": rules.record() if rules else None,
                "inbox_instructions": own.record() if own else "generic", "notes": []}
        for f in note_files(box):
            note = parse_note(f)
            entry: dict = {"note": f.name, "action": note.action}
            if note.action != "note":
                entry.update(targets=note.targets, reason=note.reason)
            errors = self._check(store, note)
            if errors:
                entry.update(status="rejected", errors=errors)
            elif note.action != "note" and disabled:
                entry["status"] = "skipped (actions disabled)"
            elif note.action == "remove":
                entry["status"] = "ready"
            else:
                entry["status"] = "dreamed, to move" if self._dreamed(f, done) else "to_dream"
            plan["notes"].append(entry)
        return plan

    # --- running --------------------------------------------------------------------------

    def _recover(self, store: dict) -> bool:
        """Cancel the store's stale dreams (a killed run left them ``running``) and run what is
        left of them, so their notes count as dreamed and are not dreamed a second time. While
        inbox actions are disabled, a correction dream is only canceled: its note stays in the
        inbox and is dreamed anew once actions are enabled again."""
        disabled = actions_disabled(self.root)
        recovered = self.dreams.recover_stale(
            store["id"], only_store=True,
            resume=lambda d: not (disabled and d["instructions"] == CORRECTION))
        for r in recovered:
            self.progress(f"{store['slug']}: stale dream {r['dream']} canceled"
                          + (f", resumed as {r['resumed']}" if r["resumed"] else "")
                          + (", not resumed: it is a correction dream and inbox actions are"
                             " disabled" if r.get("held") else ""))
        resumed = [r["resumed"] for r in recovered if r["resumed"]]
        if not resumed:
            return True
        finished = self._run_chain(resumed)
        for d in finished:
            self.progress(f"{store['slug']}: {d['id']} {d['status']} error={d['error']}")
        return all(d["status"] == "completed" for d in finished)

    def _run_chain(self, dream_ids: list[str]) -> list[dict]:
        """``run_chain`` with what is left of ``max_cost``; adds what the dreams spent."""
        budget = None if self.max_cost is None else max(0.0, self.max_cost - self.spent)
        finished = self.dreams.run_chain(dream_ids, progress=self.progress, cancel_rest=True,
                                         budget_usd=budget)
        self.spent += sum(float((d.get("usage") or {}).get("cost_usd_list_price") or 0.0)
                          for d in finished)
        return finished

    def run_store(self, slug: str) -> bool:
        store = self.stores.get(slug)
        box = self.root / store["slug"]
        ok = self._recover(store)
        files = note_files(box)
        if not files:
            self.progress(f"{store['slug']}: inbox empty")
            return ok
        removes, corrects, plain = [], [], []
        disabled = actions_disabled(self.root)
        for f in files:
            note = parse_note(f)
            if note.action == "note":
                plain.append(note)
                continue
            errors = self._check(store, note)
            if errors:
                self._reject(store, box, note, errors)
                ok = False
            elif disabled:
                self.progress(f"{store['slug']}: {f.name} left in place (inbox actions disabled)")
            else:
                (removes if note.action == "remove" else corrects).append(note)
        for note in removes:
            ok = self._remove(store, box, note) and ok
        for note in corrects:  # one dream per note, so each is checked against its own targets
            ok = self._dream(store, box, [note], CORRECTION, correction=True) and ok
        if plain:
            ok = self._dream(store, box, plain, self.inbox_text(store), correction=False) and ok
        return ok

    def _dream(self, store: dict, box: Path, notes: list[Note], instructions: str,
               correction: bool) -> bool:
        kind = "correction notes" if correction else "notes"
        by_sid: dict[str, Note] = {}
        done = self.dreams.analyzed_sessions(store["id"])
        for note in notes:
            self._release_reused_name(note.path, done)
            result = self.sessions.import_source("text", refs=[str(note.path)])
            for err in result.get("errors", []):
                self.progress(f"{store['slug']}: import error {err}")
            sid = self._session_id(note.path)
            if sid:
                by_sid[sid] = note
            else:
                self.progress(f"{store['slug']}: {note.path.name} not imported")
        done = self.dreams.analyzed_sessions(store["id"])
        todo = [sid for sid in by_sid if sid not in done]
        self.progress(f"{store['slug']}: {len(notes)} {kind}, {len(todo)} to dream")
        ok, finished = True, []
        if todo and self.max_cost is not None and self.spent >= self.max_cost:
            self.progress(f"{store['slug']}: cost limit of ${self.max_cost:.2f} reached;"
                          f" {len(todo)} {kind} left for the next run")
            ok, todo = False, []
        if todo:
            opts = DreamOptions(analyzer_model=self.model, organizer_model=self.model,
                                in_place=True, group_size=20,
                                parallel=1 if correction else self.parallel,
                                final_organize=not correction, protect=list(self.protect),
                                max_cost_usd=self.max_cost)
            chain = self.dreams.create_chain(store["id"], todo, model=self.model,
                                             instructions=instructions, options=opts)
            finished = self._run_chain([d["id"] for d in chain])
            for d in finished:
                self.progress(f"{store['slug']}: {d['id']} {d['status']} error={d['error']}")
            ok = all(d["status"] == "completed" for d in finished)
            done = self.dreams.analyzed_sessions(store["id"])
        for sid, note in by_sid.items():
            if sid not in done or not note.path.exists():
                continue
            record = None
            if correction:
                record = self._correction_record(store, note, sid, finished, set(note.targets))
                if record["dream"] is None:  # cannot happen for an analyzed session; be safe
                    self.progress(f"{store['slug']}: {note.path.name}: no dream found for"
                                  f" {sid}; left in place")
                    ok = False
                    continue
                if record["status"] == "not_applied":
                    ok = False
            key = self._key(note.path)
            self._file_away(box, note, "done", record)
            self._release(key, sid)  # filed: the name is free for the next note
        return ok

    @staticmethod
    def _took(store: dict, sid: str, d: dict) -> bool:
        """Whether dream ``d`` took session ``sid`` into ``store``."""
        return (any(o.get("memory_store_id") == store["id"] for o in d["outputs"] or [])
                and any(i["type"] == "sessions" and sid in i["session_ids"]
                        for i in d["inputs"]))

    def _dreams_of(self, store: dict, sid: str) -> list[dict]:
        """Every ended dream that took session ``sid`` into ``store``, newest first (dreams
        created in the same second in the order they were created)."""
        with self.dreams._lock:
            rows = self.dreams.db.execute(
                "select id from dreams where status in ('completed','failed','canceled')"
                " order by created_at desc, rowid desc").fetchall()
        return [d for d in (self.dreams.get(r[0]) for r in rows) if self._took(store, sid, d)]

    def _dream_of(self, store: dict, sid: str, finished: list[dict]) -> dict | None:
        """The dream of this run, or else the latest earlier dream, that took session ``sid``
        into ``store``."""
        for d in finished:
            if self._took(store, sid, d):
                return d
        return next(iter(self._dreams_of(store, sid)), None)

    def _partial_before(self, store: dict, sid: str, dream: dict) -> list[dict]:
        """Dreams before ``dream`` that took session ``sid`` into ``store`` in place, began
        writing it and did not complete (a killed run, a resumed dream's origin), oldest
        first: they may have made the note's change already."""
        dreams = self._dreams_of(store, sid)
        later = next((n for n, d in enumerate(dreams) if d["id"] == dream["id"]), len(dreams))
        return [d for d in reversed(dreams[later + 1:]) if d["status"] != "completed"
                and ((d.get("report") or {}).get("restore_point"))]

    def _correction_record(self, store: dict, note: Note, sid: str, finished: list[dict],
                           allowed: set[str]) -> dict:
        dream = self._dream_of(store, sid, finished)
        record = self._record(store, note, status="applied" if dream else "not_dreamed",
                              dream=dream and dream["id"], session=sid, changed=None,
                              out_of_scope=None)
        report = (dream or {}).get("report") or {}
        start = report.get("restore_point") or {}
        restored = sorted({r["path"] for r in (report.get("protected") or {}).get("restored", [])}
                          & allowed)
        if restored:
            record.update(status="not_applied", restored=restored)
            self.progress(f"{store['slug']}: {note.path.name}: NOT APPLIED: the dream wrote"
                          f" back the fixed file(s) {', '.join(restored)}; edit them by hand")
        this_run = any(d["id"] == (dream or {}).get("id") for d in finished)
        if dream and dream["status"] != "completed" and not this_run:
            # an earlier run's dream that did not complete (e.g. canceled by stale-dream
            # recovery): later dreams wrote the store since, so a diff to HEAD would blame them
            record["restore_point"] = start.get("tag")
            if record["status"] == "applied":
                record["status"] = "applied_unverified"
                self.progress(f"{store['slug']}: {note.path.name}: applied_unverified: dream"
                              f" {dream['id']} did not complete; its changes cannot be told"
                              f" apart from later dreams (check with dms git {store['slug']}"
                              f" -- diff {start.get('tag')})")
        elif dream and start.get("type") == "git_tag":
            end = f"dream/{dream['id']}" if dream["status"] == "completed" else "HEAD"
            proc = self.stores.repo(store).git("diff", "--name-only", start["tag"], end,
                                               check=False)
            changed = sorted("/" + p for p in proc.stdout.decode().split("\n") if p.strip())
            out = [p for p in changed
                   if p not in allowed and posixpath.basename(p) != "_index.md"]
            record.update(changed=changed, out_of_scope=out, restore_point=start["tag"])
            partial = (self._partial_before(store, sid, dream)
                       if not allowed & set(changed) and record["status"] == "applied" else [])
            if partial:
                # e.g. a killed run's analyzer made the change before this dream resumed it
                first = (partial[0]["report"]["restore_point"] or {}).get("tag")
                record.update(status="applied_unverified", restore_point=first or start["tag"],
                              earlier_dreams=[d["id"] for d in partial])
                self.progress(f"{store['slug']}: {note.path.name}: applied_unverified: dream"
                              f" {dream['id']} changed none of its targets, but the earlier"
                              f" dream(s) {', '.join(record['earlier_dreams'])} of this note did"
                              " not complete and may have made the change (check with dms git"
                              f" {store['slug']} -- diff {record['restore_point']})")
            elif not allowed & set(changed) and record["status"] == "applied":
                record["status"] = "not_applied"
                self.progress(f"{store['slug']}: {note.path.name}: NOT APPLIED: the correction"
                              " dream changed none of its targets")
            if out:
                self.progress(f"{store['slug']}: {note.path.name}: the correction dream also"
                              f" changed {', '.join(out)} (check with dms git {store['slug']}"
                              f" -- diff {start['tag']})")
        return record

    def _remove(self, store: dict, box: Path, note: Note) -> bool:
        actor = f"inbox:{note.path.name}"
        reason = f"{note.reason}\n\nRequested by inbox note {note.path.name}."
        try:
            self.stores.sync(store["id"], actor="external")
            stem = re.sub(r"[^A-Za-z0-9._-]+", "-", note.path.stem).strip("-.") or "note"
            tag = f"pre-inbox/{time.strftime('%Y%m%dT%H%M%S')}-{stem}"
            restore = tag if self.stores.tag(store["id"], tag) else None
            removed = []
            for t in note.targets:
                try:
                    mem = self.stores.retrieve(store["id"], path=t)
                except NotFound:
                    removed.append({"path": t, "status": "already_absent"})
                    continue
                self.stores.delete_memory(store["id"], mem["id"], actor=actor, reason=reason)
                removed.append({"path": t, "status": "removed", "memory_id": mem["id"],
                                "sha256": mem["content_sha256"], "bytes": mem["size"]})
            gone = [r["path"] for r in removed]
            index_lines = self._drop_index_lines(store, gone, actor)
            dangling = self._dangling(store, gone)
        except (StoreError, OSError) as exc:
            self.progress(f"{store['slug']}: {note.path.name} FAILED {type(exc).__name__}: {exc};"
                          " left in place for the next run")
            return False
        steps = undo_steps(store["slug"], restore, self.stores.is_protected(store["id"]))
        record = self._record(store, note, status="applied", restore_point=restore,
                              removed=removed, index_lines_removed=index_lines,
                              dangling_links=dangling, undo_steps=steps,
                              undo=" && ".join(steps) if steps else
                              "dms version list / retrieve: the deleted content is kept as a"
                              " version")
        self._file_away(box, note, "done", record)
        done = [r["path"] for r in removed if r["status"] == "removed"]
        self.progress(f"{store['slug']}: {note.path.name}: removed {', '.join(done) or 'nothing'}"
                      f" ({note.reason}); restore point {restore}"
                      + (f"; links left in {', '.join(dangling)}" if dangling else ""))
        return True

    def _live(self, store: dict) -> list[dict]:
        return self.stores.list_memories(store["id"], "/", depth=0)

    def _drop_index_lines(self, store: dict, gone: list[str], actor: str) -> int:
        if not gone:
            return 0
        line_link = re.compile(r"\s*(?:[-*+]\s*)?(?:" + "|".join(link_pattern(p) for p in gone)
                               + ")")
        count = 0
        for mem in self._live(store):
            if posixpath.basename(mem["path"]) != "_index.md":
                continue
            content = self.stores.retrieve(store["id"], memory_id=mem["id"])["content"]
            lines = content.splitlines(keepends=True)
            kept = [line for line in lines if not line_link.match(line)]
            if len(kept) != len(lines):
                count += len(lines) - len(kept)
                self.stores.update_memory(store["id"], mem["id"], content="".join(kept),
                                          actor=actor)
        return count

    def _dangling(self, store: dict, gone: list[str]) -> list[str]:
        if not gone:
            return []
        link = re.compile("|".join(link_pattern(p) for p in gone))
        mount = self.stores.mount(store)
        out = []
        for mem in self._live(store):
            file = mount / mem["path"].lstrip("/")
            try:
                if link.search(file.read_text(encoding="utf-8", errors="replace")):
                    out.append(mem["path"])
            except OSError:
                continue
        return sorted(out)

    # --- bookkeeping ----------------------------------------------------------------------

    def _record(self, store: dict, note: Note, **fields) -> dict:
        return {"at": ids.now(), "store": store["slug"], "note": note.path.name,
                "action": note.action, "targets": note.targets, "reason": note.reason, **fields}

    def _reject(self, store: dict, box: Path, note: Note, errors: list[str]) -> None:
        record = self._record(store, note, status="rejected", errors=errors)
        self._file_away(box, note, "rejected", record)
        self.progress(f"{store['slug']}: {note.path.name} REJECTED: {'; '.join(errors)}"
                      f" (moved to {box.name}/rejected/)")

    @staticmethod
    def _free_name(target: Path, name: str) -> Path:
        """``target/name``, or ``<stem>-2.md``, ``<stem>-3.md``, ... when that name (or its
        result file) is taken, so an earlier note and its record are never overwritten."""
        stem, suffix = Path(name).stem, Path(name).suffix
        n, moved = 1, target / name
        while moved.exists() or moved.with_name(moved.name + ".result.json").exists():
            n += 1
            moved = target / f"{stem}-{n}{suffix}"
        return moved

    def _file_away(self, box: Path, note: Note, folder: str, record: dict | None) -> None:
        target = box / folder / time.strftime("%Y-%m") if folder == "done" else box / folder
        target.mkdir(parents=True, exist_ok=True)
        moved = self._free_name(target, note.path.name)
        note.path.rename(moved)
        if record is not None:
            record["filed_as"] = moved.relative_to(box).as_posix()
            moved.with_name(moved.name + ".result.json").write_text(
                json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            self._log(record)

    def _log(self, record: dict) -> None:
        with open(self.paths.records / "inbox-actions.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps(record, ensure_ascii=False) + "\n")


def inbox_stores(root: Path) -> list[str]:
    """The names of the inbox folders under ``root`` (store slugs), sorted."""
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir() if d.is_dir() and d.name[0] not in "_.")


def run_inboxes(inbox: Inbox, names: list[str], plan: bool = False) -> tuple[bool, dict]:
    """Run (or with ``plan``, plan) the inbox of each named store. An error of one store (an
    inbox folder that names no store, an archived store) is reported through
    ``inbox.progress`` and the others still run. Returns whether all went well, and the
    plans by store name."""
    ok, plans = True, {}
    for name in names:
        try:
            if plan:
                plans[name] = inbox.plan_store(name)
            else:
                ok = inbox.run_store(name) and ok
        except (StoreError, ValueError) as exc:
            inbox.progress(f"{name}: {type(exc).__name__}: {exc}")
            ok = False
    return ok, plans


def main(argv: list[str], paths: Paths | None = None) -> int:
    """``[--dry-run] [--max-cost USD] [--protect PATH ...] [store ...]``: run (or plan) every
    store that has an inbox folder, or the named ones that have one. Exit status 1 when a
    dream did not complete, a note was rejected or a store failed."""
    import argparse
    parser = argparse.ArgumentParser(prog="python -m dream_memory_store.inbox")
    parser.add_argument("stores", nargs="*")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-cost", type=float, metavar="USD")
    parser.add_argument("--protect", action="append", default=[], metavar="PATH")
    args = parser.parse_intermixed_args(argv)  # store names may come after a flag
    p = paths or get_paths()
    root = p.home / "inbox"
    # a named store without an inbox folder has nothing to do
    names = [n for n in args.stores or inbox_stores(root) if (root / n).is_dir()]
    inbox = Inbox(p, protect=args.protect, max_cost=args.max_cost)
    ok, plans = run_inboxes(inbox, names, plan=args.dry_run)
    if args.dry_run:
        print(json.dumps(plans, indent=1, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
