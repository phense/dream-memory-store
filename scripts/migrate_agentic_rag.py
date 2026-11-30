"""Migrate agentic-rag into Dream-Memory-Store, one store per domain, resumable.

Prerequisites (see docs/specs/DMS-001-dream-memory-store/plan.md):
  dms session import agentic-rag-docs "<documents.jsonl>?domain=<d>&chunk_kb=48"   (per domain)
  dms session import agentic-rag-spool <spool.sqlite>                              (optional)

For each store: optional pins become ``_pinned.md``; then the domain's input sessions are
dreamed over in place, oldest first, in batches of at most 100. Sessions a dream of the same
store already analyzed are skipped (``Dreams.analyzed_sessions``: all inputs of completed
dreams, the finished groups of failed or canceled ones), so the script can be rerun after a
failure.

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
from dream_memory_store.dream import DreamOptions, Dreams  # noqa: E402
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
    done = dreams.analyzed_sessions(store["id"])
    todo = [i for i in ids if i not in done]
    log(f"{domain}: {len(ids)} inputs, {len(todo)} to dream")
    if not todo:
        return True
    opts = DreamOptions(analyzer_model=args.model, organizer_model=args.model,
                        group_size=args.group_size, parallel=args.parallel,
                        organize_every=args.organize_every, in_place=True)
    chain = dreams.create_chain(store["id"], todo, model=args.model,
                                instructions=args.instructions, options=opts)
    for dream in chain:
        log(f"{domain}: {dream['id']} with {len(dream['inputs'][1]['session_ids'])} inputs")
    # a rerun recomputes what is left, so dreams after a failure are not kept pending
    finished = dreams.run_chain([d["id"] for d in chain], progress=log, cancel_rest=True)
    for dream in finished:
        u = dream["usage"]
        log(f"{domain}: {dream['id']} {dream['status']} cost≈${u['cost_usd_list_price']:.2f}"
            f" agents={u['agents']} denials={u['permission_denials']} error={dream['error']}")
    return all(d["status"] == "completed" for d in finished)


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
