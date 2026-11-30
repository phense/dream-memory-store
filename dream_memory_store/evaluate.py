"""``dms eval``: measure whether the memory answers questions, and keep a score history.

For every question, system and run, one isolated agent answers using only that system:

- ``dms``: the memory stores in ``DMS_HOME``, file tools scoped to their directories (Read,
  Glob, Grep). A question's ``domain`` names the store (by name, slug or id, or through
  ``store_map``); a store called ``general`` is mounted next to it when it exists.
- ``rag`` (optional): an agentic-rag MCP server, read-only (memory_search, memory_get,
  memory_neighbors), started with ``mcp_python``.

A judge agent then counts how many of the question's key facts each answer states. Tokens,
list-price cost, turns and wall time come from Claude Code's JSON result. Each run appends
one line to ``DMS_HOME/eval/history.jsonl``: the stores' git HEAD and memory count next to
the scores, so a later run shows whether the memory got better.

The agent call is one injectable function, so tests run without a model.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .config import Paths
from .mount import READING_GUIDE, index_line
from .runner import child_env, claude_binary, extract_json_object
from .store import NotFound, Stores

ANSWER_RULES = (
    "Answer the user's question in the question's language, concisely, with the concrete"
    " details (names, paths, values, dates) your memory holds. Use only what you find in the"
    " memory; if the memory does not contain the answer, say 'not found'. Do not ask questions"
    " back."
)
RAG_SYSTEM = (
    "{persona} Your long-term memory is the agentic-rag knowledge base,"
    " reachable through the memory_search, memory_get and memory_neighbors tools. Search domain"
    " '{domain}' first, then 'general'. " + ANSWER_RULES
)
DMS_SYSTEM = (
    "{persona} Your long-term memory: " + READING_GUIDE + "\n{mounts}\n" + ANSWER_RULES
)
JUDGE_SYSTEM = (
    "You grade an answer against a list of key facts. For each key fact decide whether the"
    " answer states it (paraphrase is fine; a missing detail counts as missing). Also note any"
    " statement that contradicts a key fact. Reply with only JSON:"
    ' {"facts_present": <int>, "facts_total": <int>, "contradictions": <int>,'
    ' "missing": [<short strings>]}'
)
SYSTEMS = ("dms", "rag")
NOT_FOUND = ("not found", "nicht gefunden")


def run_claude(system: str, message: str, model: str, extra: list[str], cwd: Path) -> dict:
    """One isolated ``claude -p`` answer; returns answer, cost, tokens, turns and time."""
    cmd = [claude_binary(), "-p", "--model", model, "--output-format", "json",
           "--setting-sources", "", "--settings", json.dumps({"disableAllHooks": True}),
           "--no-session-persistence", "--disable-slash-commands", "--permission-mode", "dontAsk",
           "--system-prompt", system, *extra, "--", message]
    started = time.monotonic()
    proc = subprocess.run(cmd, cwd=cwd, env=child_env(), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=900)
    seconds = time.monotonic() - started
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "answer": "", "error": (proc.stderr or proc.stdout)[-400:],
                "seconds": seconds}
    usage = data.get("usage") or {}
    failed = bool(data.get("is_error"))
    return {"ok": not failed, "answer": data.get("result") or "",
            "error": (data.get("result") or "")[:300] if failed else None,
            "cost_usd": data.get("total_cost_usd") or 0.0, "turns": data.get("num_turns"),
            "input_tokens": usage.get("input_tokens", 0)
            + usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0), "seconds": seconds,
            "denials": len(data.get("permission_denials") or [])}


def rag_extra(mcp_python: str) -> list[str]:
    config = {"mcpServers": {"agentic-rag-ro": {
        "type": "stdio", "command": mcp_python, "args": ["-m", "agentic_rag.mcp_server"],
        "env": {"RAG_READONLY": "1"}}}}
    tools = [f"mcp__agentic-rag-ro__{t}" for t in ("memory_search", "memory_get",
                                                   "memory_neighbors")]
    return ["--mcp-config", json.dumps(config), "--strict-mcp-config", "--tools", "",
            "--allowedTools", *tools]


def dms_extra(dirs: list[Path]) -> list[str]:
    allow = []
    for d in dirs:
        allow += [f"{t}(/{d.resolve().as_posix()}/**)" for t in ("Read", "Glob", "Grep")]
    extra = ["--strict-mcp-config", "--tools", "Read,Glob,Grep", "--allowedTools", *allow]
    for d in dirs:
        extra += ["--add-dir", str(d)]
    return extra


def parse_store_map(value: str | None) -> dict[str, str]:
    """``domain=store,domain=store``"""
    return dict(kv.split("=", 1) for kv in (value or "").split(",") if "=" in kv)


@dataclass
class EvalOptions:
    systems: list[str] = field(default_factory=lambda: ["dms"])
    runs: int = 1
    parallel: int = 3
    model: str = "sonnet"
    persona: str = "You are an assistant."
    mcp_python: str = "python3"
    store_map: dict[str, str] = field(default_factory=dict)
    default_store: str | None = None  # for domains that name no store (dms nightly)


class Evaluator:
    def __init__(self, paths: Paths, stores: Stores | None = None, runner=run_claude):
        self.paths = paths
        self.stores = stores or Stores(paths)
        self.runner = runner

    @property
    def history_file(self) -> Path:
        return self.paths.home / "eval" / "history.jsonl"

    # --- which stores answer --------------------------------------------------------------

    def domain_stores(self, domain: str, opts: EvalOptions) -> list[dict]:
        """The store for a question's domain, plus ``general`` when it exists."""
        ref = opts.store_map.get(domain, domain)
        try:
            main = self.stores.get(ref)
        except NotFound:
            if not opts.default_store:
                raise
            main = self.stores.get(opts.default_store)
        found = [main]
        try:
            general = self.stores.get(opts.store_map.get("general", "general"))
        except NotFound:
            general = None
        if general and general["id"] != main["id"]:
            found.append(general)
        return found

    # --- one run --------------------------------------------------------------------------

    def run(self, questions: list[dict], opts: EvalOptions, resume: dict | None = None,
            questions_name: str = "", progress=print) -> dict:
        """Answer and grade every question; returns ``{"summary", "results", "history"}``
        and appends the history line."""
        unknown = [s for s in opts.systems if s not in SYSTEMS]
        if unknown or not opts.systems:
            raise ValueError(f"systems must be among {', '.join(SYSTEMS)}, got {opts.systems}")
        for q in questions:
            missing = [k for k in ("id", "domain", "question", "facts") if k not in q]
            if missing:
                raise ValueError(f"question {q.get('id', '?')} lacks {', '.join(missing)}")
        mounts: dict[str, list[dict]] = {}
        if "dms" in opts.systems:  # resolve every store before the first token is spent
            for q in questions:
                if q["domain"] not in mounts:
                    mounts[q["domain"]] = self.domain_stores(q["domain"], opts)
        order = [(q, s, r) for q in questions for s in opts.systems for r in range(opts.runs)]
        kept: dict = {}
        if resume:
            for r in resume.get("results", []):
                if r.get("ok") and "facts_total" in (r.get("grade") or {}):
                    kept[(r["id"], r["system"], r["run"])] = r
        jobs = [j for j in order if (j[0]["id"], j[1], j[2]) not in kept]
        if resume:
            progress(f"resume: {len(kept)} kept, {len(jobs)} to run")

        def one(job):
            q, system, run = job
            if system == "rag":
                res = self.runner(RAG_SYSTEM.format(domain=q["domain"], persona=opts.persona),
                                  q["question"], opts.model, rag_extra(opts.mcp_python),
                                  Path(tempfile.gettempdir()))
            else:
                dirs = [Path(s["mount_path"]) for s in mounts[q["domain"]]]
                note = "\n".join(f"- {s['name']}: {Path(s['mount_path']).resolve()}/ (read-only)"
                                 f"\n{index_line(s['mount_path'])}" for s in mounts[q["domain"]])
                res = self.runner(DMS_SYSTEM.format(mounts=note, persona=opts.persona),
                                  q["question"], opts.model, dms_extra(dirs), dirs[0])
            res["grade"] = (self.judge(q, res.get("answer", ""), opts.model) if res.get("ok")
                            else {"score": 0})
            progress(f"{q['id']:7} {system:4} run{run} score={res['grade'].get('score')}"
                     f" cost={res.get('cost_usd', 0):.3f} t={res.get('seconds', 0):.0f}s")
            return {"id": q["id"], "domain": q["domain"], "system": system, "run": run, **res}

        with ThreadPoolExecutor(max_workers=max(1, opts.parallel)) as pool:
            fresh = list(pool.map(one, jobs))
        rank = {(q["id"], s, r): n for n, (q, s, r) in enumerate(order)}
        results = sorted([*kept.values(), *fresh],
                         key=lambda r: rank.get((r["id"], r["system"], r["run"]), len(rank)))
        summary = {system: summarize([r for r in results if r["system"] == system])
                   for system in opts.systems}
        seen: dict[str, dict] = {}
        for found in mounts.values():
            for s in found:
                seen.setdefault(s["id"], s)
        entry = {
            "timestamp": datetime.now(UTC).replace(microsecond=0).isoformat().replace(
                "+00:00", "Z"),
            "questions": questions_name, "question_count": len(questions),
            "runs": opts.runs, "model": opts.model,
            "stores": [{"slug": s["slug"], "head": self.stores.repo(s).head(),
                        "memory_count": s["memory_count"]} for s in seen.values()],
            "summary": summary,
        }
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.history_file, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return {"summary": summary, "results": results, "history": entry}

    def judge(self, question: dict, answer: str, model: str) -> dict:
        facts = "\n".join(f"- {f}" for f in question["facts"])
        msg = f"Question: {question['question']}\n\nKey facts:\n{facts}\n\nAnswer:\n{answer}"
        res = self.runner(JUDGE_SYSTEM, msg, model, ["--strict-mcp-config", "--tools", ""],
                          Path(tempfile.gettempdir()))
        grade = extract_json_object(res.get("answer", "")) or {}
        total = grade.get("facts_total") or len(question["facts"])
        present = grade.get("facts_present") or 0
        return {"score": round(present / total, 3) if total else 0.0, **grade}

    # --- history --------------------------------------------------------------------------

    def history(self, store: str | None = None) -> list[dict]:
        """The history lines, oldest first, each with ``scores`` (mean score per system) and
        ``change`` (difference to the previous listed line); ``store`` keeps only lines that
        include that store."""
        if not self.history_file.exists():
            return []
        slug = None
        if store:
            try:
                slug = self.stores.get(store)["slug"]
            except NotFound:
                slug = store  # a deleted store still has its history
        rows, previous = [], {}
        for line in self.history_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if slug and not any(s["slug"] == slug for s in entry.get("stores", [])):
                continue
            scores = {k: v.get("mean_score") for k, v in (entry.get("summary") or {}).items()}
            change = {k: round(v - previous[k], 3) for k, v in scores.items()
                      if k in previous and v is not None and previous[k] is not None}
            rows.append({"timestamp": entry.get("timestamp"),
                         "questions": entry.get("questions"),
                         "stores": [{k: (s.get(k) or "")[:12] if k == "head" else s.get(k)
                                     for k in ("slug", "head", "memory_count")}
                                    for s in entry.get("stores", [])],
                         "scores": scores, "change": change,
                         "mean_cost_usd": {k: v.get("mean_cost_usd") for k, v in
                                           (entry.get("summary") or {}).items()}})
            previous = {**previous, **scores}
        return rows


def summarize(rows: list[dict]) -> dict:
    n = len(rows) or 1
    return {
        "answers": len(rows),
        "mean_score": round(sum(r["grade"].get("score", 0) for r in rows) / n, 3),
        "contradictions": sum(r["grade"].get("contradictions", 0) or 0 for r in rows),
        "mean_cost_usd": round(sum(r.get("cost_usd", 0) or 0 for r in rows) / n, 4),
        "mean_input_tokens": round(sum(r.get("input_tokens", 0) or 0 for r in rows) / n),
        "mean_seconds": round(sum(r.get("seconds", 0) or 0 for r in rows) / n, 1),
        "mean_turns": round(sum(r.get("turns") or 0 for r in rows) / n, 1),
        "not_found": sum(any(m in r.get("answer", "").lower() for m in NOT_FOUND)
                         for r in rows),
    }


def load_questions(path: str | Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} must hold a JSON list of questions")
    return data


def evaluate_file(paths: Paths, stores: Stores, questions_file: str, opts: EvalOptions, *,
                  resume_file: str | None = None, out_file: str | None = None,
                  runner=run_claude, progress=None) -> dict:
    """Run an evaluation from a questions file and write the full results to ``out_file``
    (default ``DMS_HOME/eval/results-<time>.json``)."""
    progress = progress or (lambda m: print(m, file=sys.stderr, flush=True))
    questions = load_questions(questions_file)
    resume = json.loads(Path(resume_file).read_text(encoding="utf-8")) if resume_file else None
    evaluator = Evaluator(paths, stores, runner=runner)
    result = evaluator.run(questions, opts, resume=resume,
                           questions_name=Path(questions_file).name, progress=progress)
    if out_file:
        out = Path(out_file)
    else:
        stamp = result["history"]["timestamp"].replace(":", "").replace("-", "")
        out = paths.home / "eval" / f"results-{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": result["summary"], "results": result["results"],
                               "history": result["history"]}, indent=1, ensure_ascii=False),
                   encoding="utf-8")
    return {"summary": result["summary"], "out": str(out),
            "history": str(evaluator.history_file)}
