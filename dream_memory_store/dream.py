"""Dreams: read a memory store and past sessions, write a reorganized memory store.

Lifecycle and resource shape follow the Managed Agents Dreams API (``pending`` ->
``running`` -> ``completed`` | ``failed`` | ``canceled``; ``inputs``, ``outputs``,
``usage``, ``error``, ``archived_at``). The pipeline follows Anthropic's cookbook
"Dreaming with a dynamic workflow": one analyzer per transcript, in groups, then one
organizer, with the cookbook's prompts.

Differences, all local:

- No lead agent. The cookbook's lead agent only writes the workflow script and reports
  counts; here that orchestration is deterministic code, which costs no tokens and cannot
  deviate from the requested shape. (This is the "fold subagents into code and skills"
  advice from Anthropic's Oct 2026 article.)
- Every agent runs the newest model of the configured alias (``sonnet`` by default), on the
  local Claude account.
- Optional incremental organizing: after every ``organize_every`` changed pages a scoped
  organizer tidies only the touched files, so later analyzers find fewer duplicates.
- ``in_place``: update the input store directly (the cookbook's nightly mode) after tagging
  its git history ``pre-dream/<id>``, instead of writing a new output store (the Dreams API
  default).
- The copied inputs are deleted when the dream ends, unless ``keep_inputs`` is set;
  ``prune_records`` removes old snapshots and inputs.
- Standing store rules: a file ``DMS_HOME/instructions/<slug>.md`` reaches the analyzers and
  the organizer of every dream of that store as ``<store_rules>``, ahead of the run's own
  instructions (see :mod:`dream_memory_store.instructions`).
- More than 100 sessions become a chain of dreams (``create_chain``/``run_chain``): the first
  batch is an ordinary dream, every later one dreams in place into the store it writes.
- Fixed files: the files the mounts preload into every session (``store:access:/_pinned.md``
  in ``mounts.json``) and any ``options.protect`` path are closed to the agents by deny rules.
  If one changes anyway, the dream writes it back before the change is recorded and lists it
  under ``report.protected.restored``.
- Cost limit: ``max_cost_usd`` stops a dream between agents once the agents' reported
  list-price cost reaches it; the dream ends ``failed`` with ``error.type`` ``cost_limit`` and
  ``resume`` continues it. ``run_chain(budget_usd=...)`` shares one budget across a chain.
- Stale dreams: ``recover_stale`` cancels dreams recorded as running whose process is gone
  and, for one store, resumes them (``dms nightly`` does this before it starts).
- Audit: after the agents, ``report.audit`` lists possible secrets, dead ``[[links]]``,
  contact counts and missing fixed files, each marked ``new`` when the dream added it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

from . import audit, ids
from .config import Paths
from .db import connect, row
from .gitrepo import git_available
from .instructions import rules_block, store_rules
from .runner import AgentResult, extract_json_object, run_agent
from .sessions import Sessions
from .store import StoreError, Stores

MAX_SESSIONS = 100
STUB = re.compile(r"^\s*MOVED TO \[\[([^\]]+)\]\]\s*$")
TERMINAL = ("completed", "failed", "canceled")


def prompt(name: str) -> str:
    return resources.files("dream_memory_store").joinpath("prompts", f"{name}.md").read_text(
        encoding="utf-8")


def analyzer_preferences(instructions: str) -> str:
    text = (instructions or "").strip()
    if not text:
        return ""
    return (
        "Preferences for this run, from the developer; apply them within the methodology below, "
        "where they refine what to emphasize or how to write but do not override your role, the "
        "transcript format, or the concurrency rules above:\n"
        f"<user_instructions>\n{text}\n</user_instructions>\n\n"
    )


def organizer_preferences(instructions: str) -> str:
    text = (instructions or "").strip()
    if not text:
        return ""
    return (
        "The developer's preferences about structure or emphasis for this run; apply them within "
        f"the rules above:\n<user_instructions>\n{text}\n</user_instructions>\n\n"
    )


MAX_REPORTED_DENIALS = 100


def record_denials(report: dict, agent: str, res: AgentResult) -> None:
    """Name each refused tool call in ``report.denials`` (agent, tool, input), so a dream
    with ``usage.permission_denials`` above 0 shows what was refused without its logs."""
    listed = report.setdefault("denials", [])
    for d in getattr(res, "denials", None) or []:
        if len(listed) >= MAX_REPORTED_DENIALS:
            return
        listed.append({"agent": agent, "tool": d.get("tool"), "input": d.get("input")})


def fill(template: str, **values: str) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    return template


@dataclass
class DreamOptions:
    analyzer_model: str = "sonnet"
    organizer_model: str = "sonnet"
    group_size: int = 20
    parallel: int = 4
    organize_every: int = 0  # changed pages between scoped organizer passes; 0 = only at the end
    in_place: bool = False
    output_name: str | None = None
    agent_timeout_s: int = 1800
    final_organize: bool = True
    wait_on_limit: bool = True  # sleep until a usage limit resets, then retry the agent
    max_limit_wait_s: int = 6 * 3600
    keep_inputs: bool = False  # keep records/<dream>/inputs/ after the dream ends
    resumed_from: str | None = None  # the failed or canceled dream this one continues
    chain_into: str | None = None  # dream in place into the output store of this dream
    protect: list[str] = field(default_factory=list)  # memory paths no agent may change
    max_cost_usd: float | None = None  # stop between agents once this list-price cost is reached


LIMIT_HIT = re.compile(r"hit your .{0,40}limit", re.I)
LIMIT_RESET = re.compile(r"resets\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:\(([^)]+)\))?", re.I)


def limit_wait_seconds(error: str | None, now: datetime | None = None) -> float | None:
    """Seconds until a Claude usage limit named in ``error`` resets (plus a margin), or None
    when the error is not a usage limit. Without a readable reset time: 15 minutes."""
    if not error or not LIMIT_HIT.search(error):
        return None
    m = LIMIT_RESET.search(error)
    if not m:
        return 900.0
    hour, minute, ampm, zone = int(m[1]), int(m[2] or 0), (m[3] or "").lower(), m[4]
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(zone) if zone else None
    except Exception:  # unknown zone name: fall back to local time
        tz = None
    current = now.astimezone(tz) if now else datetime.now(tz).astimezone(tz)
    target = current.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
    if target <= current:
        target += timedelta(days=1)
    return (target - current).total_seconds() + 120


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cost_usd_list_price: float = 0.0
    agents: int = 0
    seconds: float = 0.0
    models: list[str] = field(default_factory=list)
    permission_denials: int = 0

    def add(self, r: AgentResult) -> None:
        self.permission_denials += len(getattr(r, "denials", []) or [])
        for key in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                    "cache_creation_input_tokens"):
            setattr(self, key, getattr(self, key) + int(r.usage.get(key, 0)))
        self.cost_usd_list_price += r.cost_usd
        self.agents += 1
        self.seconds += r.seconds
        for m in r.models:
            if m not in self.models:
                self.models.append(m)


class Canceled(Exception):
    pass


class CostLimit(Exception):
    pass


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def preloaded_paths(paths: Paths, stores: Stores, store_id: str) -> list[str]:
    """Memory paths the routes in ``mounts.json`` preload from ``store_id`` into sessions
    (the third part of ``store:access:/path``). Unreadable routes give none."""
    from . import routes as routing
    try:
        specs = routing.load(paths.home).all_specs()
    except (ValueError, OSError):
        return []
    found: list[str] = []
    for spec in specs:
        parts = spec.split(":", 2)
        if len(parts) < 3 or not parts[2].strip("/"):
            continue
        try:
            if stores.get(parts[0])["id"] != store_id:
                continue
        except (StoreError, KeyError):
            continue
        path = "/" + parts[2].strip().lstrip("/")
        if path not in found:
            found.append(path)
    return found


def fixed_files_note(paths: list[str]) -> str:
    if not paths:
        return ""
    return ("\nThese files are fixed: do not edit, rename, merge or stub them, and give them no"
            " MOVED TO line; a change to them is undone. " + ", ".join(paths))


class Dreams:
    def __init__(self, paths: Paths, runner=run_agent):
        self.paths = paths
        self.db = connect(paths.db)
        self.stores = Stores(paths)
        self.sessions = Sessions(paths)
        self.runner = runner
        self._lock = threading.RLock()  # one SQLite connection, shared by agent threads
        self._pids: set[int] = set()
        self._progress = print
        self._guard: tuple[str, Path, dict[str, bytes], dict] | None = None

    # --- resource -------------------------------------------------------------------------

    def create(self, store: str, session_ids: list[str], model: str = "sonnet",
               instructions: str = "", options: DreamOptions | None = None,
               organize_only: bool = False) -> dict:
        """A dream over 1-100 sessions; ``organize_only`` (a local extension) takes none and
        runs only the final organizer pass, in place."""
        opts = options or DreamOptions(analyzer_model=model, organizer_model=model)
        if organize_only:
            if session_ids:
                raise ValueError("an organize-only dream takes no sessions")
            opts.in_place, opts.final_organize = True, True
        elif not 1 <= len(session_ids) <= MAX_SESSIONS:
            raise ValueError(f"a dream takes 1 to {MAX_SESSIONS} sessions, got {len(session_ids)}")
        source = self.stores.get(store)
        if source["archived_at"]:
            raise ValueError(f"input memory store {source['id']} is archived")
        resolved = [self.sessions.get(s)["id"] for s in session_ids]
        dream_id = ids.new_id(ids.DREAM)
        inputs = [{"type": "memory_store", "memory_store_id": source["id"]},
                  {"type": "sessions", "session_ids": resolved}]
        self.db.execute(
            "insert into dreams(id,status,inputs,model,instructions,options,created_at,usage)"
            " values(?,?,?,?,?,?,?,?)",
            (dream_id, "pending", json.dumps(inputs), model, instructions,
             json.dumps(asdict(opts)), ids.now(), json.dumps(asdict(Usage()))),
        )
        return self.get(dream_id)

    def create_chain(self, store: str, session_ids: list[str], model: str = "sonnet",
                     instructions: str = "", options: DreamOptions | None = None) -> list[dict]:
        """Pending dreams over any number of sessions, in batches of at most 100.

        The first batch is an ordinary dream with ``options`` (a new output store, or in place).
        Every later batch dreams in place into the store the first one writes: the input store
        itself with ``in_place``, otherwise the first dream's output store, which exists only
        once it runs (``options.chain_into``). Run the list with ``run_chain``."""
        if not session_ids:
            raise ValueError(f"a dream takes 1 to {MAX_SESSIONS} sessions, got 0")
        source = self.stores.get(store)
        if source["archived_at"]:
            raise ValueError(f"input memory store {source['id']} is archived")
        for sid in session_ids:  # fail before any dream exists
            self.sessions.get(sid)
        opts = options or DreamOptions(analyzer_model=model, organizer_model=model)
        batches = [session_ids[i:i + MAX_SESSIONS]
                   for i in range(0, len(session_ids), MAX_SESSIONS)]
        first = self.create(source["id"], batches[0], model=model, instructions=instructions,
                            options=replace(opts))
        chain = [first]
        for batch in batches[1:]:
            later = replace(opts, in_place=True,
                            chain_into=None if opts.in_place else first["id"])
            chain.append(self.create(source["id"], batch, model=model,
                                     instructions=instructions, options=later))
        return chain

    def run_chain(self, dream_ids: list[str], progress=print,
                  cancel_rest: bool = False, budget_usd: float | None = None) -> list[dict]:
        """Run dreams one after another; stop at the first that does not complete.

        Completed dreams in the list are skipped. After a stop the remaining dreams stay
        ``pending`` (to run later, for example after ``resume``), or are canceled with
        ``cancel_rest``. ``budget_usd`` is one cost limit for all dreams this call runs:
        each gets what is left as its ``max_cost_usd`` (or its own, if lower). Returns every
        dream of the list in its current state."""
        results: list[dict] = []
        spent = 0.0
        for n, dream_id in enumerate(dream_ids):
            dream = self.get(dream_id)
            if dream["status"] == "pending":
                if budget_usd is not None:
                    self._limit_cost(dream, budget_usd - spent)
                progress(f"[chain] dream {n + 1}/{len(dream_ids)}: {dream_id}")
                dream = self.run(dream_id, progress=progress)
                spent += float((dream.get("usage") or {}).get("cost_usd_list_price") or 0.0)
            results.append(dream)
            if dream["status"] != "completed":
                rest = dream_ids[n + 1:]
                if cancel_rest:
                    for other in rest:
                        if self.get(other)["status"] == "pending":
                            self.cancel(other)
                results += [self.get(other) for other in rest]
                break
        return results

    def set_max_cost(self, dream_id: str, usd: float | None) -> dict:
        """Set or clear the cost limit of a pending dream."""
        dream = self.get(dream_id)
        if dream["status"] != "pending":
            raise ValueError(f"dream {dream_id} is {dream['status']}, not pending")
        self._set(dream_id, options={**dream["options"], "max_cost_usd": usd})
        return self.get(dream_id)

    def _limit_cost(self, dream: dict, left: float) -> None:
        opts = dict(dream["options"])
        own = opts.get("max_cost_usd")
        opts["max_cost_usd"] = round(max(0.0, left if own is None else min(own, left)), 4)
        self._set(dream["id"], options=opts)

    def stale(self, alive=pid_alive) -> list[dict]:
        """Dreams recorded as ``running`` whose process is gone."""
        with self._lock:
            rows = self.db.execute("select id, pid from dreams where status='running'"
                                   " order by created_at").fetchall()
        return [self.get(r["id"]) for r in rows if not alive(r["pid"])]

    def recover_stale(self, store: str | None = None, alive=pid_alive,
                      only_store: bool = False, resume=None) -> list[dict]:
        """Cancel every stale dream (see ``stale``), or with ``only_store`` only those that
        write ``store``. Those that write ``store`` (its output store, or its input store when
        it had none yet) are also resumed: the result lists ``{"dream", "store", "resumed"}``
        with the new pending dream's id, or ``None``. ``resume``, a function of the stale
        dream, can hold one back: it is canceled, not resumed, and its entry gets
        ``"held": True``."""
        target = self.stores.get(store)["id"] if store else None
        out = []
        for dream in self.stale(alive):
            writes = next((o["memory_store_id"] for o in dream["outputs"] or []
                           if o.get("type") == "memory_store"), None) or next(
                i["memory_store_id"] for i in dream["inputs"] if i["type"] == "memory_store")
            if only_store and writes != target:
                continue
            self.cancel(dream["id"])
            resumed = None
            if target and writes == target and resume is not None and not resume(dream):
                out.append({"dream": dream["id"], "store": writes, "resumed": None,
                            "held": True})
                continue
            if target and writes == target:
                try:
                    resumed = self.resume(dream["id"])["id"]
                except ValueError:  # nothing left to do, e.g. an inbox correction dream
                    resumed = None
            out.append({"dream": dream["id"], "store": writes, "resumed": resumed})
        return out

    def get(self, dream_id: str) -> dict:
        with self._lock:
            r = row(self.db.execute("select * from dreams where id=?", (dream_id,)).fetchone())
        if r is None:
            raise KeyError(f"dream not found: {dream_id}")
        r["type"] = "dream"
        return r

    def list(self, include_archived: bool = False, limit: int = 20) -> list[dict]:
        q = "select id from dreams" + ("" if include_archived else " where archived_at is null")
        q += " order by created_at desc limit ?"
        return [self.get(r["id"]) for r in self.db.execute(q, (min(limit, 100),))]

    def cancel(self, dream_id: str) -> dict:
        dream = self.get(dream_id)
        if dream["status"] == "canceled":
            return dream
        if dream["status"] in ("completed", "failed"):
            raise ValueError(f"cannot cancel a {dream['status']} dream")
        self._set(dream_id, status="canceled", ended_at=ids.now())
        if dream.get("pid") and dream["pid"] != os.getpid():
            try:
                os.kill(dream["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
        return self.get(dream_id)

    def archive(self, dream_id: str) -> dict:
        dream = self.get(dream_id)
        if dream["status"] not in TERMINAL:
            raise ValueError("cancel a pending or running dream before archiving it")
        if not dream["archived_at"]:
            self._set(dream_id, archived_at=ids.now())
        return self.get(dream_id)

    def analyzed_sessions(self, store: str) -> set[str]:
        """Sessions already analyzed into ``store`` (id, slug or name) by dreams that wrote it.

        A completed dream counts all its sessions. A failed or canceled one counts the
        sessions of the analyzer groups it finished (the first ``sum(report.groups[].inputs)``
        in input order) minus those named in ``report.failures`` (``NNN-<session>.txt``)."""
        store_id = self.stores.get(store)["id"]
        done: set[str] = set()
        with self._lock:
            rows = self.db.execute("select id from dreams where status in"
                                   " ('completed','failed','canceled')").fetchall()
        for (dream_id,) in rows:
            d = self.get(dream_id)
            if not any(o.get("memory_store_id") == store_id for o in d["outputs"] or []):
                continue
            session_ids = next((i["session_ids"] for i in d["inputs"]
                                if i["type"] == "sessions"), [])
            if d["status"] == "completed":
                done |= set(session_ids)
                continue
            report = d.get("report") or {}
            attempted = sum(g.get("inputs", 0) for g in report.get("groups", []))
            failed = {f["input"].split("-", 1)[1].removesuffix(".txt")
                      for f in report.get("failures", []) if "-" in f.get("input", "")}
            done |= {i for i in session_ids[:attempted] if i not in failed}
        return done

    def resume(self, dream_id: str) -> dict:
        """A new, pending dream that continues a failed or canceled one.

        It takes the sessions of ``dream_id`` that no dream has analyzed into its output store
        yet, with the same model, instructions and options, and writes in place into that
        output store. With nothing left it is an organize-only dream, so the store still gets
        its final organizer pass; a dream that had no such pass (``final_organize`` off, as an
        inbox correction dream) has nothing left to resume and raises ``ValueError``.
        ``options.resumed_from`` names ``dream_id``."""
        dream = self.get(dream_id)
        if dream["status"] not in ("failed", "canceled"):
            hint = " (cancel a dream whose process is gone first)" if dream["status"] == \
                "running" else ""
            raise ValueError(f"dream {dream_id} is {dream['status']}; only a failed or canceled"
                             f" dream can be resumed{hint}")
        opts = DreamOptions(**dream["options"])
        opts.resumed_from = dream_id
        session_ids = next((i["session_ids"] for i in dream["inputs"]
                            if i["type"] == "sessions"), [])
        outputs = [o["memory_store_id"] for o in dream["outputs"] or []
                   if o.get("type") == "memory_store"]
        if outputs:
            target = outputs[0]
            opts.in_place, opts.chain_into = True, None
        else:  # failed before it had an output store: start over as the original would
            # (a later batch of a chain keeps chain_into and looks up its store again)
            target = next(i["memory_store_id"] for i in dream["inputs"]
                          if i["type"] == "memory_store")
        done = self.analyzed_sessions(target) if outputs else set()
        remaining = [s for s in session_ids if s not in done]
        if not remaining and not opts.final_organize:
            raise ValueError(f"dream {dream_id} has nothing left to resume: its sessions are"
                             " analyzed and it runs no organizer pass")
        return self.create(target, remaining, model=dream["model"],
                           instructions=dream["instructions"], options=opts,
                           organize_only=not remaining)

    def _set(self, dream_id: str, **fields) -> None:
        enc = {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in fields.items()}
        sets = ",".join(f"{k}=?" for k in enc)
        with self._lock:
            self.db.execute(f"update dreams set {sets} where id=?", (*enc.values(), dream_id))

    def _agent(self, dream_id: str, opts: DreamOptions, **kw) -> AgentResult:
        """Run one agent; on a usage limit, wait for the reset and run it again."""
        for _ in range(4):
            res = self.runner(**kw)
            wait = None if res.ok or not opts.wait_on_limit else limit_wait_seconds(res.error)
            if wait is None or wait > opts.max_limit_wait_s:
                return res
            self._progress(f"[{dream_id}] usage limit reached; waiting {wait / 60:.0f} min"
                           f" ({res.error})")
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                self._check_canceled(dream_id)
                time.sleep(min(60.0, max(0.0, deadline - time.monotonic())))
        return res

    def _check_cost(self, usage: Usage, opts: DreamOptions) -> None:
        if opts.max_cost_usd is not None:
            with self._lock:
                spent = usage.cost_usd_list_price
            if spent >= opts.max_cost_usd:
                raise CostLimit()

    def _check_canceled(self, dream_id: str) -> None:
        if self.get(dream_id)["status"] == "canceled":
            raise Canceled()

    def _register_pid(self, pid: int, alive: bool) -> None:
        with self._lock:
            (self._pids.add if alive else self._pids.discard)(pid)

    def _kill_agents(self) -> None:
        with self._lock:
            pids = list(self._pids)
        for pid in pids:
            try:
                os.killpg(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass

    def _on_sigterm(self, signum, frame):
        self._kill_agents()
        raise Canceled()

    # --- pipeline -------------------------------------------------------------------------

    def run(self, dream_id: str, progress=print) -> dict:
        dream = self.get(dream_id)
        if dream["status"] != "pending":
            raise ValueError(f"dream {dream_id} is {dream['status']}, not pending")
        opts = DreamOptions(**dream["options"])
        self._progress = progress
        usage = Usage()
        records = self.paths.records / dream_id
        records.mkdir(parents=True, exist_ok=True)
        records.chmod(0o700)
        (records / "logs").mkdir(exist_ok=True)
        self._set(dream_id, status="running", started_at=ids.now(), pid=os.getpid())
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, self._on_sigterm)
        store_in = next(i for i in dream["inputs"] if i["type"] == "memory_store")
        session_ids = next(i for i in dream["inputs"] if i["type"] == "sessions")["session_ids"]
        report: dict = {"inputs_expected": len(session_ids), "inputs_processed": 0,
                        "failures": [], "organized": False, "index_entries": None,
                        "changes": [], "groups": [], "organizer_passes": [], "denials": []}
        output = None
        was_protected = False
        mem_dir, fixed, audit_before = None, {}, None
        try:
            if opts.chain_into:  # a later batch of a chain: the first batch's output store
                store_in = {"type": "memory_store",
                            "memory_store_id": self._output_of(opts.chain_into)}
                self._set(dream_id, inputs=[store_in, {"type": "sessions",
                                                       "session_ids": session_ids}])
            source = self.stores.get(store_in["memory_store_id"])
            if opts.in_place:
                report["restore_point"] = self._restore_point(source, dream_id, records)
                self._set(dream_id, report=report)
                output = source
            else:
                name = opts.output_name or f"{source['name']} dream {ids.now()[:10]} {dream_id[-6:]}"
                output = self.stores.clone(source["id"], name, actor=f"{dream_id}:clone")
            self._set(dream_id, outputs=[{"type": "memory_store",
                                          "memory_store_id": output["id"]}])
            was_protected = self.stores.is_protected(output["id"])
            self.stores.protect(output["id"], writable=True)
            mem_dir = Path(output["mount_path"]).resolve()
            fixed = self._fix_files(dream_id, source, mem_dir, opts, report)
            audit_before = audit.audit_store(mem_dir, sorted(fixed))
            inputs_dir = records / "inputs"
            inputs_dir.mkdir(exist_ok=True)
            input_paths = []
            for n, sid in enumerate(session_ids, 1):
                target = inputs_dir / f"{n:03d}-{sid}.txt"
                shutil.copyfile(self.sessions.file(sid), target)
                target.chmod(0o400)
                input_paths.append(target.resolve())
            inputs_dir.chmod(0o500)
            rules = store_rules(self.paths, self.stores, source)
            if rules is not None:
                report["store_rules"] = rules.record()
            analyzer_system = fill(prompt("analyzer_system"), mem_dir=str(mem_dir),
                                   run_preferences=rules_block(rules)
                                   + analyzer_preferences(dream["instructions"]))
            analyzer_system = analyzer_system.replace("/mnt/session/uploads/",
                                                      f"{inputs_dir.resolve()}/")
            deny = [mem_dir / p.lstrip("/") for p in sorted(fixed)]
            organizer_system = fill(prompt("organizer_system"), mem_dir=str(mem_dir),
                                    run_preferences=rules_block(rules)
                                    + organizer_preferences(dream["instructions"]))
            pending_pages: set[str] = set()
            groups = [input_paths[i:i + opts.group_size]
                      for i in range(0, len(input_paths), opts.group_size)]
            for g, group in enumerate(groups, 1):
                self._check_canceled(dream_id)
                self._check_cost(usage, opts)
                progress(f"[{dream_id}] group {g}/{len(groups)}: {len(group)} analyzers")
                results = self._analyze_group(dream_id, group, analyzer_system, mem_dir,
                                              inputs_dir, opts, records, usage, deny)
                notes = []
                for path, res in results:
                    record_denials(report, f"analyzer-{path.stem}", res)
                    if res.ok:
                        report["inputs_processed"] += 1
                        summary = (extract_json_object(res.text) or {}).get("summary", "")
                        notes.append(f"{path.name}: {str(summary).strip()[:600]}")
                    else:
                        report["failures"].append({"input": path.name, "reason": res.error})
                        notes.append(f"{path.name}: FAILED {res.error}")
                self._restore_fixed(f"analyzers:group{g}")
                changes = self.stores.sync(output["id"], actor=f"{dream_id}:analyzers:group{g}",
                                           message="\n".join(notes))
                touched = self._changed_paths(changes)
                pending_pages |= touched
                report["groups"].append({"group": g, "inputs": len(group),
                                         "pages_changed": len(touched)})
                self._set(dream_id, usage=asdict(usage), report=report)
                last = g == len(groups)
                if opts.organize_every and len(pending_pages) >= opts.organize_every and not (
                        last and opts.final_organize):
                    self._organize(dream_id, organizer_system, mem_dir, opts, records, usage,
                                   report, scope=sorted(pending_pages), label=f"scoped{g}",
                                   deny=deny)
                    pending_pages.clear()
            self._check_canceled(dream_id)
            if opts.final_organize:
                self._check_cost(usage, opts)
                progress(f"[{dream_id}] organizer")
                self._organize(dream_id, organizer_system, mem_dir, opts, records, usage, report,
                               scope=None, label="final", deny=deny)
            self._restore_fixed("stub-sweep")
            report["stubs_removed"] = self._sweep_stubs(output, dream_id, fixed)
            report["index_entries_counted"] = self._count_index(mem_dir)
            status, error = "completed", None
            if report["inputs_processed"] < report["inputs_expected"]:
                status = "failed"
                error = {"type": "inputs_not_processed",
                         "message": f"{len(report['failures'])} input(s) not analyzed"}
            elif opts.final_organize and not report["organized"]:
                status = "failed"
                error = {"type": "organizer_failed", "message": "the organizer did not finish"}
        except Canceled:
            status, error = "canceled", None
        except CostLimit:
            status, error = "failed", {
                "type": "cost_limit",
                "message": f"stopped at ${usage.cost_usd_list_price:.2f} of the"
                           f" ${opts.max_cost_usd:.2f} limit (list price); `dms dream resume"
                           f" {dream_id}` continues"}
        except Exception as exc:  # keep partial output, as the API does
            status, error = "failed", {"type": "internal_error",
                                       "message": f"{type(exc).__name__}: {exc}"}
        finally:
            self._kill_agents()
            if output is not None:
                try:
                    self._restore_fixed("final")
                    self._guard = None
                    self.stores.sync(output["id"], actor=f"{dream_id}:final")
                    if mem_dir is not None:  # also after a failed, canceled or stopped dream
                        report["audit"] = audit.diff(audit_before,
                                                     audit.audit_store(mem_dir, sorted(fixed)))
                finally:
                    if was_protected:  # leave the store as accessible as it was before
                        self.stores.protect(output["id"], writable=False)
        if self.get(dream_id)["status"] == "canceled":
            status = "canceled"
        if output is not None and status == "completed":
            self.stores.tag(output["id"], f"dream/{dream_id}")
        if not opts.keep_inputs:
            remove_tree(records / "inputs")
        report_path = records / "report.json"
        report_path.write_text(json.dumps({"report": report, "usage": asdict(usage)}, indent=1),
                               encoding="utf-8")
        self._set(dream_id, status=status, ended_at=ids.now(), usage=asdict(usage),
                  report=report, error=error, pid=None)
        return self.get(dream_id)

    def _output_of(self, dream_id: str) -> str:
        outputs = [o["memory_store_id"] for o in self.get(dream_id)["outputs"] or []
                   if o.get("type") == "memory_store"]
        if not outputs:
            raise ValueError(f"dream {dream_id} has no output store to continue")
        return outputs[0]

    def _fix_files(self, dream_id: str, source: dict, mem_dir: Path, opts: DreamOptions,
                   report: dict) -> dict[str, bytes]:
        """Remember the fixed files of this dream (``options.protect`` and the paths the routes
        preload from the input store) as they are now; ``_restore_fixed`` writes them back."""
        wanted = list(opts.protect)
        for path in preloaded_paths(self.paths, self.stores, source["id"]):
            if path not in wanted:
                wanted.append(path)
        fixed: dict[str, bytes] = {}
        for path in wanted:
            path = "/" + path.strip().lstrip("/")
            file = mem_dir / path.lstrip("/")
            if file.is_file():
                fixed[path] = file.read_bytes()
        report["protected"] = {"paths": sorted(fixed), "restored": []}
        self._guard = (dream_id, mem_dir, fixed, report)
        return fixed

    def _restore_fixed(self, stage: str) -> list[str]:
        """Write back every fixed file an agent changed, renamed or deleted, before the
        change is recorded as a version."""
        if not self._guard:
            return []
        dream_id, mem_dir, fixed, report = self._guard
        restored = []
        for path, content in fixed.items():
            file = mem_dir / path.lstrip("/")
            try:
                now = file.read_bytes()
            except OSError:
                now = None
            if now == content:
                continue
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
            restored.append(path)
            report["protected"]["restored"].append(
                {"path": path, "stage": stage, "was": "deleted" if now is None else "changed"})
            self._progress(f"[{dream_id}] restored fixed file {path} ({stage})")
        return restored

    def _restore_point(self, store: dict, dream_id: str, records: Path) -> dict:
        """Mark the state an in-place dream starts from: record pending direct edits, then tag
        HEAD ``pre-dream/<id>``. Without git or without a first commit, copy the files to
        ``records/<dream>/store-before/`` instead."""
        self.stores.sync(store["id"], actor="external")
        tag = f"pre-dream/{dream_id}"
        commit = self.stores.tag(store["id"], tag) if git_available() else None
        if commit:
            return {"type": "git_tag", "tag": tag, "commit": commit,
                    "change": self.stores.last_change(store["id"])}
        target = records / "store-before"
        self.stores.snapshot(store["id"], target)
        return {"type": "snapshot", "path": str(target)}

    def prune_records(self, older_than_days: int = 30, dry_run: bool = False) -> dict:
        """Delete ``store-before/`` and ``inputs/`` of dreams that ended (completed, failed or
        canceled) more than ``older_than_days`` days ago. Logs and ``report.json`` stay;
        pending and running dreams are never touched."""
        cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).replace(
            microsecond=0).isoformat().replace("+00:00", "Z")
        removed, total = [], 0
        with self._lock:
            rows = self.db.execute(
                "select id, ended_at, created_at from dreams where status in"
                " ('completed','failed','canceled') order by created_at").fetchall()
        for r in rows:
            if (r["ended_at"] or r["created_at"]) >= cutoff:
                continue
            for name in ("store-before", "inputs"):
                path = self.paths.records / r["id"] / name
                if not path.is_dir():
                    continue
                size = tree_size(path)
                if not dry_run:
                    remove_tree(path)
                removed.append({"dream": r["id"], "path": str(path), "bytes": size})
                total += size
        return {"dry_run": dry_run, "older_than_days": older_than_days, "removed": removed,
                "bytes": total}

    def _analyze_group(self, dream_id, group, system, mem_dir, inputs_dir, opts, records, usage,
                       deny=()):
        def one(path: Path):
            self._check_canceled(dream_id)
            self._check_cost(usage, opts)
            message = (
                f"Your assigned transcript file: {path}\n"
                f"The shared memory directory: {mem_dir}\n"
                "If the root _index.md points to group index files (<group>/_index.md), add your"
                " index entries to the matching group index instead of the root.\n"
                f"Every memory file you read or write lies inside {mem_dir}/; start every path"
                " with that prefix.\n"
                "When you are done, reply with only the JSON object {\"summary\": \"...\"}."
            ) + fixed_files_note(["/" + Path(d).relative_to(mem_dir).as_posix() for d in deny])
            res = self._agent(dream_id, opts, system_prompt=system, message=message, cwd=mem_dir,
                              model=opts.analyzer_model, write_dirs=[mem_dir], deny_paths=list(deny),
                              read_dirs=[inputs_dir.resolve()], timeout_s=opts.agent_timeout_s,
                              log_path=records / "logs" / f"analyzer-{path.stem}.json",
                              register_pid=self._register_pid)
            if res.ok and extract_json_object(res.text) is None:
                res.text = json.dumps({"summary": res.text.strip()[:2000]})
            with self._lock:
                usage.add(res)
            return path, res

        with ThreadPoolExecutor(max_workers=max(1, opts.parallel)) as pool:
            return list(pool.map(one, group))

    def _organize(self, dream_id, system, mem_dir, opts, records, usage, report, scope, label,
                  deny=()):
        if scope is None:
            message = (f"The memory directory is {mem_dir}. All analyzers have finished. "
                       "Organize the whole directory as your instructions describe. Every path"
                       f" you read or write starts with {mem_dir}/.")
            message += index_budget_note(mem_dir)
        else:
            listing = "\n".join(scope[:400])
            message = (
                f"The memory directory is {mem_dir}. A group of analyzers has just finished; more"
                " groups will follow, so this is an intermediate pass. Limit it to the files below"
                " (paths relative to the memory directory), the files they link to, and files that"
                " duplicate them; keep _index.md correct for every file you touch. Every path you"
                f" read or write starts with {mem_dir}/.\n<changed>\n"
                f"{listing}\n</changed>"
            )
        message += fixed_files_note(["/" + Path(d).relative_to(mem_dir).as_posix() for d in deny])
        res = self._agent(dream_id, opts, system_prompt=system, message=message, cwd=mem_dir,
                          model=opts.organizer_model, write_dirs=[mem_dir], read_dirs=[],
                          deny_paths=list(deny),
                          timeout_s=opts.agent_timeout_s * 2,
                          log_path=records / "logs" / f"organizer-{label}.json",
                          register_pid=self._register_pid)
        usage.add(res)
        record_denials(report, f"organizer-{label}", res)
        result = extract_json_object(res.text) or {}
        notes = [str(c).strip()[:300] for c in (result.get("changes") or [])][:60]
        if not res.ok:
            notes.insert(0, f"FAILED {res.error}")
        self._restore_fixed(f"organizer:{label}")
        changes = self.stores.sync(dream_id_store(self, dream_id),
                                   actor=f"{dream_id}:organizer:{label}",
                                   message="\n".join(notes))
        report["organizer_passes"].append({
            "label": label, "ok": res.ok, "scope": None if scope is None else len(scope),
            "pages_changed": len(self._changed_paths(changes)), "error": res.error})
        if scope is None:
            report["organized"] = res.ok
            report["index_entries"] = result.get("index_entries")
            report["changes"] = result.get("changes") or []
        self._set(dream_id, usage=asdict(usage), report=report)

    @staticmethod
    def _changed_paths(changes: dict) -> set[str]:
        out = set(changes.get("created", [])) | set(changes.get("modified", []))
        out |= {r["to"] for r in changes.get("renamed", [])}
        return out

    def _sweep_stubs(self, store: dict, dream_id: str, fixed=()) -> list[str]:
        mount = Path(store["mount_path"])
        removed = []
        for file in sorted(mount.rglob("*.md")):
            if "/" + file.relative_to(mount).as_posix() in fixed:
                continue
            try:
                text = file.read_text(encoding="utf-8")
            except OSError:
                continue
            if STUB.match(text):
                file.unlink()
                removed.append("/" + file.relative_to(mount).as_posix())
        if removed:
            self.stores.sync(store["id"], actor=f"{dream_id}:stub-sweep")
        return removed

    @staticmethod
    def _count_index(mem_dir: Path) -> int | None:
        """Index entries for memory files, across the root and any group indexes."""
        indexes = sorted(Path(mem_dir).rglob("_index.md"))
        if not indexes:
            return None
        count = 0
        for index in indexes:
            for line in index.read_text(encoding="utf-8").splitlines():
                link = re.match(r"\s*[-*]?\s*\[\[([^\]|]+)", line)
                if link and not link.group(1).rstrip("/").endswith("_index"):
                    count += 1
        return count



INDEX_BUDGET_BYTES = 20_000


def index_budget_note(mem_dir: Path) -> str:
    """Task text for the final organizer when the root index has outgrown a quick read.

    It sets a size budget, not a layout: the organizer chooses the groups itself."""
    index = Path(mem_dir) / "_index.md"
    if not index.exists():
        return ""
    size = len(index.read_bytes())
    if size <= INDEX_BUDGET_BYTES:
        return ""
    return (
        f"\n\nThe root _index.md is {size // 1000} KB, too large for an agent to read whole. In"
        " this pass, give the index levels, choosing the grouping yourself: the root _index.md"
        " becomes a short catalog (under about 8 KB) with one line per group, each linking to"
        " that group's own index file (for example [[<group>/_index]]) with one sentence on what"
        " the group covers; each group index lists its memory files, one line each, as your"
        " instructions describe for _index.md. Every memory file must be reachable from the root"
        " in two steps. This replaces the one-line-per-file rule for the root index only; group"
        " folders may stay as they are or follow the grouping."
    )


def tree_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def remove_tree(path: Path) -> None:
    """Delete a records folder, including the read-only ``inputs/`` (folder 0500, files 0400)."""
    path = Path(path)
    if not path.is_dir():
        return
    for root, _, _ in os.walk(path):
        os.chmod(root, 0o700)
    shutil.rmtree(path)


def dream_id_store(dreams: Dreams, dream_id: str) -> str:
    outputs = dreams.get(dream_id)["outputs"]
    return next(o["memory_store_id"] for o in outputs if o["type"] == "memory_store")
