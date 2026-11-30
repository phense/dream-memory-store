"""Compare agentic-rag and Dream-Memory-Store on the same questions.

For every question and system, one isolated Sonnet agent answers using only that system:

- ``rag``: the agentic-rag MCP server, read-only (memory_search, memory_get, memory_neighbors)
- ``dms``: the memory-store directories, file tools scoped to them (Read, Glob, Grep)

A Sonnet judge then scores each answer against the question's key facts. Tokens, list-price
cost, turns and wall time come from Claude Code's JSON result.

Usage:
  python3 scripts/eval/compare.py --questions my-questions.json --stores-root <memory dir> \
      --runs 2 --out results.json

Questions file format: see questions.example.json (id, domain, question, key facts). The
domain names the agentic-rag domain and the store directory (override with --store-map).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dream_memory_store.runner import child_env, claude_binary, extract_json_object  # noqa: E402

import subprocess  # noqa: E402

HERE = Path(__file__).resolve().parent
ANSWER_RULES = (
    "Answer the user's question in the question's language, concisely, with the concrete details (names,"
    " paths, values, dates) your memory holds. Use only what you find in the memory; if the"
    " memory does not contain the answer, say 'not found'. Do not ask questions back."
)
RAG_SYSTEM = (
    "{persona} Your long-term memory is the agentic-rag knowledge base,"
    " reachable through the memory_search, memory_get and memory_neighbors tools. Search domain"
    " '{domain}' first, then 'general'. " + ANSWER_RULES
)
DMS_SYSTEM = (
    "{persona} Your long-term memory is mounted as directories of"
    " small linked Markdown files. Start with each store's _index.md, use Grep and Glob to find"
    " files, and Read them.\n{mounts}\n" + ANSWER_RULES
)
JUDGE_SYSTEM = (
    "You grade an answer against a list of key facts. For each key fact decide whether the"
    " answer states it (paraphrase is fine; a missing detail counts as missing). Also note any"
    " statement that contradicts a key fact. Reply with only JSON:"
    ' {"facts_present": <int>, "facts_total": <int>, "contradictions": <int>,'
    ' "missing": [<short strings>]}'
)


def run_claude(system: str, message: str, model: str, extra: list[str], cwd: Path) -> dict:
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


def judge(question: dict, answer: str, model: str) -> dict:
    facts = "\n".join(f"- {f}" for f in question["facts"])
    msg = f"Question: {question['question']}\n\nKey facts:\n{facts}\n\nAnswer:\n{answer}"
    res = run_claude(JUDGE_SYSTEM, msg, model, ["--strict-mcp-config", "--tools", ""], Path("/tmp"))
    grade = extract_json_object(res.get("answer", "")) or {}
    total = grade.get("facts_total") or len(question["facts"])
    present = grade.get("facts_present") or 0
    return {"score": round(present / total, 3) if total else 0.0, **grade}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--questions", default=str(HERE / "questions.example.json"))
    p.add_argument("--persona", default="You are an assistant.",
                   help="first sentence of both answer prompts, e.g. your team's role")
    p.add_argument("--stores-root", required=True, help="the DMS memory directory")
    p.add_argument("--store-map", default="", help="domain=store-dir,... (default: same name)")
    p.add_argument("--mcp-python", default="python3",
                   help="python that can import agentic_rag (for the rag system)")
    p.add_argument("--systems", default="rag,dms")
    p.add_argument("--runs", type=int, default=2)
    p.add_argument("--model", default="sonnet")
    p.add_argument("--parallel", type=int, default=3)
    p.add_argument("--out", required=True)
    p.add_argument("--resume", help="earlier results file: keep its graded answers and rerun"
                                    " only failed or ungraded ones")
    args = p.parse_args()
    questions = json.loads(Path(args.questions).read_text())
    root = Path(args.stores_root)
    mapping = dict(kv.split("=", 1) for kv in args.store_map.split(",") if "=" in kv)
    jobs = [(q, s, r) for q in questions for s in args.systems.split(",") for r in range(args.runs)]
    kept: dict = {}
    if args.resume:
        for r in json.loads(Path(args.resume).read_text())["results"]:
            if r.get("ok") and "facts_total" in (r.get("grade") or {}):
                kept[(r["id"], r["system"], r["run"])] = r
        jobs = [j for j in jobs if (j[0]["id"], j[1], j[2]) not in kept]
        print(f"resume: {len(kept)} kept, {len(jobs)} to run", flush=True)

    def one(job):
        q, system, run = job
        if system == "rag":
            res = run_claude(RAG_SYSTEM.format(domain=q["domain"], persona=args.persona), q["question"], args.model,
                             rag_extra(args.mcp_python), Path("/tmp"))
        else:
            dirs = [root / mapping.get(q["domain"], q["domain"])]
            general = root / mapping.get("general", "general")
            if general.exists() and general not in dirs:
                dirs.append(general)
            mounts = "\n".join(f"- {d.name}: {d.resolve()}/ (read-only)" for d in dirs)
            res = run_claude(DMS_SYSTEM.format(mounts=mounts, persona=args.persona), q["question"], args.model,
                             dms_extra(dirs), dirs[0])
        res["grade"] = judge(q, res.get("answer", ""), args.model) if res["ok"] else {"score": 0}
        print(f"{q['id']:7} {system:4} run{run} score={res['grade'].get('score')}"
              f" cost={res.get('cost_usd', 0):.3f} t={res.get('seconds', 0):.0f}s", flush=True)
        return {"id": q["id"], "domain": q["domain"], "system": system, "run": run, **res}

    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        fresh = list(pool.map(one, jobs))
    order = {(q["id"], s, r): n for n, (q, s, r) in enumerate(
        (q, s, r) for q in questions for s in args.systems.split(",") for r in range(args.runs))}
    results = sorted([*kept.values(), *fresh], key=lambda r: order[(r["id"], r["system"], r["run"])])
    summary = {}
    for system in args.systems.split(","):
        rows = [r for r in results if r["system"] == system]
        n = len(rows) or 1
        summary[system] = {
            "answers": len(rows),
            "mean_score": round(sum(r["grade"].get("score", 0) for r in rows) / n, 3),
            "contradictions": sum(r["grade"].get("contradictions", 0) or 0 for r in rows),
            "mean_cost_usd": round(sum(r.get("cost_usd", 0) for r in rows) / n, 4),
            "mean_input_tokens": round(sum(r.get("input_tokens", 0) for r in rows) / n),
            "mean_seconds": round(sum(r.get("seconds", 0) for r in rows) / n, 1),
            "mean_turns": round(sum(r.get("turns") or 0 for r in rows) / n, 1),
            "not_found": sum(any(m in r.get("answer", "").lower()
                                 for m in ("not found", "nicht gefunden")) for r in rows),
        }
    Path(args.out).write_text(json.dumps({"summary": summary, "results": results}, indent=1,
                                         ensure_ascii=False))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
