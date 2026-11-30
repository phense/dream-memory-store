"""Migrate agentic-rag into Dream-Memory-Store, one store per domain, resumable.

Prerequisites (see docs/specs/DMS-001-dream-memory-store/plan.md):
  dms session import agentic-rag-docs "<documents.jsonl>?domain=<d>&chunk_kb=48"   (per domain)
  dms session import agentic-rag-spool <spool.sqlite>                              (optional)

For each store: optional pins become ``_pinned.md``; then the domain's input sessions are
dreamed over in place, oldest first, in batches of at most 100. Sessions already covered by a
completed dream of the same store are skipped, so the script can be rerun after a failure.

Usage:
  python3 scripts/migrate_agentic_rag.py --domains general,ops [--with-spool general]
      [--pins pins.jsonl --pins-store team] [--group-size 8] [--organize-every 40]
      [--instructions-file my-instructions.txt]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dream_memory_store.config import paths as get_paths  # noqa: E402
from dream_memory_store.dream import MAX_SESSIONS, DreamOptions, Dreams  # noqa: E402
from dream_memory_store.sessions import Sessions  # noqa: E402
from dream_memory_store.store import Conflict, Stores  # noqa: E402

INSTRUCTIONS = (
    "The inputs are knowledge entries exported from an agentic-rag knowledge base plus a few"
    " session transcripts. Entries carry their own dates: keep those dates with each fact and"
    " treat later entries as possible corrections of earlier ones. Write memory files in the"
    " language of the sources, keeping identifiers, commands and paths as they are. Leave"
    " _pinned.md unchanged."
)


def log(msg: str) -> None:
    print(msg, flush=True)


def covered(dreams: Dreams, store_id: str) -> set[str]:
    """Sessions already analyzed into the store: every input of a completed dream, and of a
    failed or canceled one the inputs of the groups it ran, minus those that failed."""
    done: set[str] = set()
    for (dream_id,) in dreams.db.execute(
            "select id from dreams where status in ('completed','failed','canceled')"):
        d = dreams.get(dream_id)
        if not any(o.get("memory_store_id") == store_id for o in d["outputs"]):
            continue
        ids = next((i["session_ids"] for i in d["inputs"] if i["type"] == "sessions"), [])
        if d["status"] == "completed":
            done |= set(ids)
            continue
        report = d.get("report") or {}
        attempted = sum(g.get("inputs", 0) for g in report.get("groups", []))
        failed = {f["input"].split("-", 1)[1].removesuffix(".txt")
                  for f in report.get("failures", []) if "-" in f.get("input", "")}
        done |= {i for i in ids[:attempted] if i not in failed}
    return done


def seed_pins(stores: Stores, store: str, pins_file: Path) -> None:
    pins = [json.loads(line) for line in pins_file.read_text().splitlines() if line.strip()]
    lines = ["# Pinned rules (taken over from agentic-rag pins)", ""]
    lines += [f"- {p['body'].strip()}" for p in pins]
    try:
        stores.create_memory(store, "/_pinned.md", "\n".join(lines) + "\n", actor="migration:pins")
        log(f"{store}: _pinned.md with {len(pins)} rules")
    except Conflict:
        log(f"{store}: _pinned.md exists, left as is")


def migrate(domain: str, args, stores: Stores, sessions: Sessions, dreams: Dreams) -> bool:
    store = stores.get(domain)
    ids = [s["id"] for s in sessions.list(source="agentic-rag-docs")
           if s["metadata"].get("domain") == domain]
    if domain in args.with_spool:
        ids += [s["id"] for s in sessions.list(source="agentic-rag-spool")]
    todo = [i for i in ids if i not in covered(dreams, store["id"])]
    log(f"{domain}: {len(ids)} inputs, {len(todo)} to dream")
    ok = True
    for start in range(0, len(todo), MAX_SESSIONS):
        batch = todo[start:start + MAX_SESSIONS]
        opts = DreamOptions(analyzer_model=args.model, organizer_model=args.model,
                            group_size=args.group_size, parallel=args.parallel,
                            organize_every=args.organize_every, in_place=True)
        dream = dreams.create(store["id"], batch, model=args.model, instructions=args.instructions,
                              options=opts)
        log(f"{domain}: {dream['id']} with {len(batch)} inputs")
        dream = dreams.run(dream["id"], progress=log)
        u = dream["usage"]
        log(f"{domain}: {dream['id']} {dream['status']} cost≈${u['cost_usd_list_price']:.2f}"
            f" agents={u['agents']} denials={u['permission_denials']} error={dream['error']}")
        ok = ok and dream["status"] == "completed"
        if not ok:
            break
    return ok


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--domains", required=True)
    p.add_argument("--with-spool", default="", help="domains that also take the spool sessions")
    p.add_argument("--pins")
    p.add_argument("--pins-store", default="general")
    p.add_argument("--instructions-file", help="dream instructions (default: a generic text)")
    p.add_argument("--model", default="sonnet")
    p.add_argument("--group-size", type=int, default=8)
    p.add_argument("--parallel", type=int, default=3)
    p.add_argument("--organize-every", type=int, default=40)
    args = p.parse_args()
    args.with_spool = [d for d in args.with_spool.split(",") if d]
    args.instructions = (Path(args.instructions_file).read_text(encoding="utf-8").strip()
                         if args.instructions_file else INSTRUCTIONS)
    paths = get_paths()
    stores, sessions, dreams = Stores(paths), Sessions(paths), Dreams(paths)
    if args.pins and args.pins_store in args.domains.split(","):
        seed_pins(stores, args.pins_store, Path(args.pins))
    ok = True
    for domain in [d for d in args.domains.split(",") if d]:
        ok = migrate(domain, args, stores, sessions, dreams) and ok
    log("ALL DONE" if ok else "STOPPED WITH FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
