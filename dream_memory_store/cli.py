"""``dms``: command line for memory stores, sessions and dreams."""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import adapters, doctor
from .config import paths as get_paths
from .audit import audit_store, conflicts
from .dream import DreamOptions, Dreams, preloaded_paths
from .evaluate import EvalOptions, Evaluator, evaluate_file, parse_store_map
from . import routes as routing
from .inbox import Inbox
from .install import install, settings_path
from .mount import (Mount, claude_permissions, commit, mount_note, payload_cwd, read_payload,
                    session_start, session_start_output)
from .sessions import Sessions, file_digest, text_files
from .store import StoreError, Stores


def out(value) -> None:
    print(json.dumps(value, indent=1, ensure_ascii=False, default=str))


def parse_since(value: str | None) -> datetime | None:
    if not value:
        return None
    m = re.fullmatch(r"(\d+)([hdm])", value)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"h": timedelta(hours=n), "d": timedelta(days=n), "m": timedelta(minutes=n)}[unit]
        return datetime.now(UTC) - delta
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z") if dt else None


def parse_mounts(values: list[str]) -> list[Mount]:
    """``store[:read_only|read_write[:preload-path]]``"""
    mounts = []
    for value in values:
        parts = value.split(":", 2)
        access = parts[1] if len(parts) > 1 and parts[1] else "read_only"
        if access not in ("read_only", "read_write"):
            raise ValueError(f"access must be read_only or read_write, not {access!r} in {value!r}")
        mounts.append(Mount(store=parts[0], access=access,
                            preload=parts[2] if len(parts) > 2 else None))
    return mounts


def read_content(args) -> str | None:
    if getattr(args, "file", None):
        return Path(args.file).read_text(encoding="utf-8")
    return getattr(args, "content", None)


DETACH_HELP = ("run in a background process in its own session (start_new_session), so it"
               " outlives the shell that started it; output goes to records/<dream>.log")
COST_HELP = ("stop between agents once the agents' reported cost reaches this many US dollars"
             " (list price); the dream ends failed with error cost_limit, `dms dream resume`"
             " continues it")
PROTECT_HELP = ("memory path no dreaming agent may change, e.g. /_pinned.md (repeatable); the"
                " paths mounts.json preloads from the store are fixed anyway")

INBOX_PROTECT_HELP = PROTECT_HELP + ("; removal and correction notes that name one are"
                                     " rejected")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dms", description=__doc__)
    p.add_argument("--home", help="data directory (default $DMS_HOME or"
                                  " ~/.local/share/dream-memory-store)")
    sub = p.add_subparsers(dest="cmd", required=True)

    st = sub.add_parser("store", help="memory stores").add_subparsers(dest="action", required=True)
    s = st.add_parser("create"); s.add_argument("name"); s.add_argument("--description", default="")
    s = st.add_parser("list"); s.add_argument("--all", action="store_true")
    for name in ("get", "archive"):
        st.add_parser(name).add_argument("store")
    s = st.add_parser("delete"); s.add_argument("store"); s.add_argument("--yes", action="store_true")
    s = st.add_parser("sync"); s.add_argument("store"); s.add_argument("--actor", default="manual")
    s = st.add_parser("protect"); s.add_argument("store")
    s.add_argument("--writable", action="store_true", help="lift protection instead")
    s = st.add_parser("export"); s.add_argument("store"); s.add_argument("dir")
    s = st.add_parser("import"); s.add_argument("store"); s.add_argument("dir")
    s = st.add_parser("clone"); s.add_argument("store"); s.add_argument("name")
    s = st.add_parser("log", help="the store's git history (committed automatically)")
    s.add_argument("store"); s.add_argument("--limit", type=int, default=20)
    s = st.add_parser("remote", help="show, set or remove the git remote the store is shared"
                                     " through")
    s.add_argument("store"); s.add_argument("url", nargs="?")
    s.add_argument("--unset", action="store_true", help="remove the remote")
    s = st.add_parser("push", help="push the store's history and tags to its remote")
    s.add_argument("store")
    s.add_argument("--force", action="store_true",
                   help="overwrite the remote history (after redaction or git-rebuild)")
    s = st.add_parser("pull", help="fast-forward the store to its remote and record the"
                                   " changes as versions")
    s.add_argument("store")
    s = st.add_parser("audit", help="list possible secrets, dead [[links]], contact counts and"
                                    " missing fixed files of a store")
    s.add_argument("store")
    s = st.add_parser("git-rebuild", help="recreate the git history from the recorded versions"
                                          " (backfill for stores from before git history)")
    s.add_argument("store")
    s = sub.add_parser("git", help="run git on a store's history, e.g. dms git team-wiki log -p")
    s.add_argument("store"); s.add_argument("args", nargs=argparse.REMAINDER)

    me = sub.add_parser("memory", help="memories in a store").add_subparsers(dest="action",
                                                                             required=True)
    s = me.add_parser("list"); s.add_argument("store"); s.add_argument("--prefix", default="/")
    s.add_argument("--depth", type=int, default=0)
    s = me.add_parser("get"); s.add_argument("store"); s.add_argument("--id"); s.add_argument("--path")
    s = me.add_parser("create"); s.add_argument("store"); s.add_argument("path")
    s.add_argument("--content"); s.add_argument("--file")
    s = me.add_parser("update"); s.add_argument("store"); s.add_argument("id")
    s.add_argument("--content"); s.add_argument("--file"); s.add_argument("--path", dest="new_path")
    s.add_argument("--precondition", help="content_sha256 the memory must still have")
    s = me.add_parser("delete"); s.add_argument("store"); s.add_argument("id")

    ve = sub.add_parser("version", help="memory versions").add_subparsers(dest="action",
                                                                          required=True)
    s = ve.add_parser("list"); s.add_argument("store"); s.add_argument("--memory")
    s.add_argument("--limit", type=int, default=50)
    s = ve.add_parser("get"); s.add_argument("store"); s.add_argument("version")
    s = ve.add_parser("redact"); s.add_argument("store"); s.add_argument("version")
    s = ve.add_parser("prune"); s.add_argument("store"); s.add_argument("--days", type=int, default=30)

    se = sub.add_parser("session", help="session transcripts").add_subparsers(dest="action",
                                                                              required=True)
    s = se.add_parser("import", help="import sessions from a source")
    s.add_argument("source", choices=sorted(adapters.ADAPTERS))
    s.add_argument("refs", nargs="*", help="files (needed for export- and agentic-rag sources)")
    s.add_argument("--since", help="only files changed since (24h, 7d, ISO time)")
    s.add_argument("--project", help="only sessions whose project path contains this")
    s = se.add_parser("list"); s.add_argument("--source"); s.add_argument("--project")
    s.add_argument("--since"); s.add_argument("--limit", type=int)
    s.add_argument("--ids", action="store_true", help="print ids only")
    s = se.add_parser("show"); s.add_argument("session")
    se.add_parser("sources")

    dr = sub.add_parser("dream", help="dreams").add_subparsers(dest="action", required=True)
    s = dr.add_parser("organize", help="run only the final organizer pass over a store, in"
                                       " place: fixes frontmatter, links and _index.md (and"
                                       " gives a large index levels); it merges only the"
                                       " duplicates it happens to notice in one pass, so it"
                                       " is no thorough de-duplication of a large store")
    s.add_argument("--store", required=True)
    s.add_argument("--model", default=os.environ.get("DMS_MODEL", "sonnet"))
    s.add_argument("--instructions", default="")
    s.add_argument("--protect", action="append", default=[], help=PROTECT_HELP)
    s.add_argument("--max-cost", type=float, metavar="USD", help=COST_HELP)
    s.add_argument("--detach", action="store_true", help=DETACH_HELP)
    s = dr.add_parser("create")
    s.add_argument("--store", required=True)
    s.add_argument("--sessions", help="comma-separated session ids")
    s.add_argument("--sessions-file", help="file with one session id per line")
    s.add_argument("--model", default=os.environ.get("DMS_MODEL", "sonnet"),
                   help="model alias or id for all dreaming agents (default: sonnet = newest)")
    s.add_argument("--organizer-model")
    s.add_argument("--instructions", default="")
    s.add_argument("--in-place", action="store_true", help="update the input store directly")
    s.add_argument("--output-name")
    s.add_argument("--group-size", type=int, default=20)
    s.add_argument("--parallel", type=int, default=int(os.environ.get("DMS_PARALLEL", "4")))
    s.add_argument("--organize-every", type=int, default=0,
                   help="scoped organizer pass after this many changed pages (0: only at the end)")
    s.add_argument("--timeout", type=int, default=1800, help="seconds per agent")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--wait", action="store_true", help="run now and wait")
    s.add_argument("--no-limit-wait", action="store_true",
                   help="fail an agent on a usage limit instead of waiting for the reset")
    g.add_argument("--detach", action="store_true", help=DETACH_HELP)
    s.add_argument("--keep-inputs", action="store_true",
                   help="keep the copied transcripts in records/<dream>/inputs/ after the dream")
    s.add_argument("--protect", action="append", default=[], help=PROTECT_HELP)
    s.add_argument("--max-cost", type=float, metavar="USD",
                   help=COST_HELP + "; with more than 100 sessions one limit for the chain")
    s = dr.add_parser("resume", help="continue a failed or canceled dream with the sessions it"
                                     " did not analyze, in place into its output store")
    s.add_argument("dream")
    s.add_argument("--max-cost", type=float, metavar="USD",
                   help="cost limit for the new dream (default: the one the dream had)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--wait", action="store_true", help="run now and wait")
    g.add_argument("--detach", action="store_true", help=DETACH_HELP)
    s = dr.add_parser("run-chain", help="run pending dreams one after another, stopping at the"
                                        " first that does not complete")
    s.add_argument("dreams", nargs="+")
    s.add_argument("--max-cost", type=float, metavar="USD",
                   help="one cost limit (US dollars, list price) for all dreams this run starts")
    s = dr.add_parser("prune-records", help="delete store-before/ and inputs/ of dreams that"
                                            " ended more than N days ago")
    s.add_argument("--older-than-days", type=int, default=30)
    s.add_argument("--dry-run", action="store_true", help="only list what would be removed")
    for name in ("get", "cancel", "archive", "run"):
        dr.add_parser(name).add_argument("dream")
    s = dr.add_parser("list"); s.add_argument("--all", action="store_true")
    s.add_argument("--limit", type=int, default=20)

    s = sub.add_parser("mount-note", help="the text that tells a session where its stores are")
    s.add_argument("--store", action="append", default=[],
                   help="store[:read_only|read_write[:preload-path]] (repeatable); without it,"
                        " the routes in DMS_HOME/mounts.json for --cwd")
    s.add_argument("--cwd", help="project directory the routes are matched against"
                                 " (default: the current directory)")
    s = sub.add_parser("hook", help="session hooks")
    s.add_argument("kind", choices=["session-start", "commit", "claude-session-start",
                                    "claude-permissions", "claude-commit"],
                   help="session-start: mount note for a SessionStart hook; commit: for"
                        " Stop/SessionEnd hooks, records and commits what the session wrote to"
                        " its read_write stores; claude-*: the same for Claude Code")
    s.add_argument("--client", choices=["claude", "codex", "agy"], default="claude",
                   help="hook protocol of the agent (default claude)")
    s.add_argument("--store", action="append", default=[],
                   help="without it, the stores come from DMS_HOME/mounts.json, matched"
                        " against the session's working directory")

    s = sub.add_parser("routes", help="show which stores DMS_HOME/mounts.json gives a"
                                      " project directory")
    s.add_argument("--cwd", help="project directory (default: the current directory)")

    s = sub.add_parser("install", help="write the hooks (and Claude Code permissions) for"
                                       " stores into Claude Code, Codex or Antigravity")
    target = s.add_mutually_exclusive_group(required=True)
    target.add_argument("--claude", dest="target", action="store_const", const="claude",
                        help="Claude Code: settings.json hooks and permissions")
    target.add_argument("--codex", dest="target", action="store_const", const="codex",
                        help="Codex: hooks.json")
    target.add_argument("--agy", dest="target", action="store_const", const="agy",
                        help="Antigravity: ~/.gemini/config/hooks.json")
    s.add_argument("--store", action="append", default=[],
                   help="store[:read_only|read_write[:preload-path]] (repeatable); every run"
                        " lists all stores, it replaces what an earlier run wrote")
    s.add_argument("--routes", action="store_true",
                   help="hooks pick the stores per session from DMS_HOME/mounts.json")
    s.add_argument("--scope", choices=["user", "project"], default="user",
                   help="user: ~/.claude/settings.json or ~/.codex/hooks.json; project:"
                        " <dir>/.claude/settings.json or <dir>/.codex/hooks.json")
    s.add_argument("--project-dir", help="project directory for --scope project (default: cwd)")
    s.add_argument("--settings", help="settings file to change (overrides --scope)")
    s.add_argument("--dry-run", action="store_true", help="print the result, change nothing")
    s.add_argument("--uninstall", action="store_true",
                   help="remove only the entries dms wrote")
    s.add_argument("--trust", action="store_true",
                   help="Codex only: afterwards mark the dms hooks as trusted through"
                        " `codex app-server`, as the Codex app does; untrusted hooks do not run")
    s = sub.add_parser("doctor", help="check the Claude CLI, login, git, disk space, stores"
                                      " and stale dreams")
    s.add_argument("--json", action="store_true", help="print the checks as JSON")

    s = sub.add_parser("conflicts", help="list the CONFLICT lines the organizer left in a store"
                                         " for a person to settle, with file and line")
    s.add_argument("store")
    s.add_argument("--count", action="store_true", help="print only the number")

    s = sub.add_parser("search", help="rank a store's files by query terms (for people;"
                                      " agents use their own grep)")
    s.add_argument("store"); s.add_argument("query"); s.add_argument("--limit", type=int, default=10)

    s = sub.add_parser("eval", help="score how well the stores answer a questions file;"
                                    " `dms eval history` shows the trend")
    s.add_argument("action", nargs="?", choices=["run", "history"], default="run")
    s.add_argument("--questions", help="JSON list of {id, domain, question, facts}")
    s.add_argument("--store-map", default="",
                   help="domain=store,... (default: a store named like the domain)")
    s.add_argument("--systems", default="dms", help="comma-separated: dms, rag")
    s.add_argument("--runs", type=int, default=1, help="answers per question and system")
    s.add_argument("--parallel", type=int, default=3)
    s.add_argument("--model", default=os.environ.get("DMS_MODEL", "sonnet"),
                   help="model for the answering agents and the judge")
    s.add_argument("--persona", default="You are an assistant.",
                   help="first sentence of the answer prompt, e.g. your team's role")
    s.add_argument("--mcp-python", default="python3",
                   help="python that can import agentic_rag (only for the rag system)")
    s.add_argument("--resume", help="earlier results file: keep its graded answers and rerun"
                                    " only failed or ungraded ones")
    s.add_argument("--out", help="results file (default: DMS_HOME/eval/results-<time>.json)")
    s.add_argument("--store", help="history: only runs that included this store")

    ib = sub.add_parser("inbox", help="notes dropped into DMS_HOME/inbox/<store>/: plain"
                                      " notes, removal and correction requests"
                        ).add_subparsers(dest="action", required=True)
    s = ib.add_parser("plan", help="show what `inbox run` would do; imports, dreams and moves"
                                   " nothing")
    s.add_argument("stores", nargs="*", help="default: every store with an inbox folder")
    s.add_argument("--protect", action="append", default=[], help=INBOX_PROTECT_HELP)
    s = ib.add_parser("run", help="apply removals, dream corrections and notes, in place")
    s.add_argument("stores", nargs="*", help="default: every store with an inbox folder")
    s.add_argument("--model", default=os.environ.get("DMS_MODEL", "sonnet"))
    s.add_argument("--parallel", type=int, default=int(os.environ.get("DMS_PARALLEL", "3")))
    s.add_argument("--protect", action="append", default=[], help=INBOX_PROTECT_HELP)
    s.add_argument("--max-cost", type=float, metavar="USD",
                   help="one cost limit (US dollars, list price) for the whole inbox run: every"
                        " store and note together; notes left when it is reached stay in the"
                        " inbox for the next run")

    s = sub.add_parser("nightly", help="import new sessions and dream over them in place")
    s.add_argument("--store", required=True)
    s.add_argument("--source", default="claude-code,codex,agy",
                   help="comma-separated session sources; text:<glob> adds note files"
                        " (.md, .txt, .log), e.g. 'claude-code,text:~/notes/**/*.md'; a"
                        " comma inside {...} belongs to the glob")
    s.add_argument("--exclude-text", action="append", default=[], metavar="GLOB",
                   help="skip note files whose path or name matches, e.g. MEMORY.md"
                        " (repeatable)")
    s.add_argument("--project", action="append",
                   help="only sessions whose project path contains this; repeat or separate"
                        " with commas for several projects")
    s.add_argument("--exclude-project", action="append",
                   help="skip sessions whose project path contains this, e.g. a subfolder"
                        " where tools run claude -p; repeat or separate with commas")
    s.add_argument("--state", help="name of the run's state file (nightly-<name>.json,"
                                   " default: the store's slug); give two runs into the same"
                                   " store different names so each keeps its own last run")
    s.add_argument("--since", help="override the window start (default: last run, else 24h)")
    s.add_argument("--model", default=os.environ.get("DMS_MODEL", "sonnet"))
    s.add_argument("--instructions", default="")
    s.add_argument("--organize-every", type=int, default=0)
    s.add_argument("--parallel", type=int, default=int(os.environ.get("DMS_PARALLEL", "4")))
    s.add_argument("--eval-questions", help="after a night whose dreams all completed, run"
                                            " `dms eval` with this questions file")
    s.add_argument("--protect", action="append", default=[], help=PROTECT_HELP)
    s.add_argument("--max-cost", type=float, metavar="USD",
                   help="one cost limit (US dollars, list price) for the whole night: resumed"
                        " and new dreams together; a dream that reaches it ends failed, the"
                        " window stays open and the next night continues")
    s.add_argument("--no-recover", action="store_true",
                   help="leave dreams whose process is gone alone (default: cancel them and"
                        " resume those of this store before the new sessions)")
    return p


def cmd_store(args, stores: Stores):
    a = args.action
    if a == "create":
        return out(stores.create(args.name, args.description))
    if a == "list":
        return out(stores.list(include_archived=args.all))
    if a == "get":
        return out(stores.get(args.store))
    if a == "archive":
        return out(stores.archive(args.store))
    if a == "delete":
        if not args.yes:
            raise SystemExit("deleting a store removes its memories and versions; add --yes")
        stores.delete(args.store)
        return out({"deleted": args.store})
    if a == "sync":
        return out(stores.sync(args.store, actor=args.actor))
    if a == "protect":
        stores.protect(args.store, writable=args.writable)
        return out({"store": args.store, "protected": stores.is_protected(args.store)})
    if a == "export":
        return out({"exported_to": str(stores.snapshot(args.store, Path(args.dir)))})
    if a == "import":
        return out(stores.import_dir(args.store, Path(args.dir), actor="import"))
    if a == "clone":
        return out(stores.clone(args.store, args.name))
    if a == "log":
        return out(stores.git_log(args.store, args.limit))
    if a == "git-rebuild":
        return out(stores.rebuild_git(args.store))
    if a == "audit":
        store = stores.get(args.store)
        fixed = preloaded_paths(stores.paths, stores, store["id"])
        return out({"store": store["id"], "slug": store["slug"],
                    **audit_store(store["mount_path"], fixed)})
    if a == "remote":
        if args.unset and args.url:
            raise ValueError("give a URL or --unset, not both")
        if args.unset or args.url:
            return out(stores.set_remote(args.store, None if args.unset else args.url))
        store = stores.get(args.store)
        return out({"store": store["id"], "slug": store["slug"],
                    "remote": (store.get("metadata") or {}).get("remote")})
    if a == "push":
        return out(stores.push(args.store, force=args.force))
    if a == "pull":
        return out(stores.pull(args.store))


def cmd_memory(args, stores: Stores):
    a = args.action
    if a == "list":
        return out(stores.list_memories(args.store, args.prefix, args.depth))
    if a == "get":
        return out(stores.retrieve(args.store, memory_id=args.id, path=args.path))
    if a == "create":
        return out(stores.create_memory(args.store, args.path, read_content(args) or "",
                                        actor="cli"))
    if a == "update":
        return out(stores.update_memory(args.store, args.id, content=read_content(args),
                                        path=args.new_path,
                                        precondition_sha256=args.precondition, actor="cli"))
    if a == "delete":
        stores.delete_memory(args.store, args.id, actor="cli")
        return out({"deleted": args.id})


def cmd_version(args, stores: Stores):
    a = args.action
    if a == "list":
        return out(stores.list_versions(args.store, args.memory, args.limit))
    if a == "get":
        return out(stores.retrieve_version(args.store, args.version))
    if a == "redact":
        return out(stores.redact_version(args.store, args.version))
    if a == "prune":
        return out({"pruned": stores.prune_versions(args.store, args.days)})


def cmd_session(args, sessions: Sessions):
    a = args.action
    if a == "sources":
        return out({k: v.description for k, v in adapters.ADAPTERS.items()})
    if a == "import":
        since = parse_since(args.since)
        return out(sessions.import_source(args.source, args.refs or None,
                                          since=since.timestamp() if since else None,
                                          project=args.project))
    if a == "list":
        rows = sessions.list(args.source, args.project, iso(parse_since(args.since)), args.limit)
        if args.ids:
            print("\n".join(r["id"] for r in rows))
            return None
        return out([{k: r[k] for k in ("id", "source", "title", "project", "created_at",
                                       "size")} for r in rows])
    if a == "show":
        print(sessions.text(args.session))


def dream_options(args) -> DreamOptions:
    return DreamOptions(
        analyzer_model=args.model, organizer_model=getattr(args, "organizer_model", None)
        or args.model, group_size=getattr(args, "group_size", 20), parallel=args.parallel,
        organize_every=args.organize_every, in_place=getattr(args, "in_place", False),
        output_name=getattr(args, "output_name", None),
        agent_timeout_s=getattr(args, "timeout", 1800),
        wait_on_limit=not getattr(args, "no_limit_wait", False),
        keep_inputs=getattr(args, "keep_inputs", False),
        protect=protect_paths(getattr(args, "protect", None)),
        max_cost_usd=getattr(args, "max_cost", None))


def protect_paths(values: list[str] | None) -> list[str]:
    """``--protect`` values as memory paths with a leading slash."""
    return ["/" + v.strip().lstrip("/") for v in values or [] if v.strip().strip("/")]


def detach(dream: dict, home: Path, *command: str) -> dict:
    """Run ``dms <command>`` in a background process logging to ``records/<dream>.log``."""
    log = home / "records" / f"{dream['id']}.log"
    with open(log, "ab") as handle:
        subprocess.Popen([sys.executable, "-m", "dream_memory_store", "--home", str(home),
                          *command], stdout=handle, stderr=handle, start_new_session=True)
    return {**dream, "log": str(log)}


def chain_result(dreams: list[dict]) -> dict:
    """``{"dreams": [...]}``; after a stop also ``next``: how to continue the chain."""
    result: dict = {"dreams": dreams}
    for n, dream in enumerate(dreams):
        if dream["status"] not in ("completed", "pending"):
            rest = [d["id"] for d in dreams[n + 1:] if d["status"] == "pending"]
            result["next"] = [f"dms dream resume {dream['id']} --wait"]
            if rest:
                result["next"].append("dms dream run-chain " + " ".join(rest))
            break
    return result


def run_chain_now(dreams: Dreams, dream_ids: list[str], budget: float | None = None) -> int:
    done = dreams.run_chain(dream_ids, progress=lambda m: print(m, file=sys.stderr),
                            budget_usd=budget)
    out(chain_result(done))
    return 0 if all(d["status"] == "completed" for d in done) else 1


def run_now(dreams: Dreams, dream_id: str) -> int:
    done = dreams.run(dream_id, progress=lambda m: print(m, file=sys.stderr))
    out(done)
    return 0 if done["status"] == "completed" else 1


def cmd_dream(args, dreams: Dreams, home: Path):
    a = args.action
    if a == "resume":
        dream = dreams.resume(args.dream)
        if args.max_cost is not None:
            dream = dreams.set_max_cost(dream["id"], args.max_cost)
        if args.wait:
            return run_now(dreams, dream["id"])
        if args.detach:
            dream = detach(dream, home, "dream", "run", dream["id"])
        return out(dream)
    if a == "create":
        ids_ = []
        if args.sessions:
            ids_ += [s.strip() for s in args.sessions.split(",") if s.strip()]
        if args.sessions_file:
            ids_ += [s.strip() for s in Path(args.sessions_file).read_text().split() if s.strip()]
        chain = dreams.create_chain(args.store, ids_, model=args.model,
                                    instructions=args.instructions, options=dream_options(args))
        if len(chain) > 1:  # more than 100 sessions
            chain_ids = [d["id"] for d in chain]
            if args.wait:
                return run_chain_now(dreams, chain_ids, args.max_cost)
            if args.detach:
                extra = ["--max-cost", str(args.max_cost)] if args.max_cost is not None else []
                log = detach(chain[0], home, "dream", "run-chain", *extra, *chain_ids)["log"]
                return out({"dreams": chain, "log": log})
            budget = f"--max-cost {args.max_cost} " if args.max_cost is not None else ""
            return out({"dreams": chain,
                        "run": f"dms dream run-chain {budget}" + " ".join(chain_ids)})
        dream = chain[0]
        if args.wait:
            return run_now(dreams, dream["id"])
        if args.detach:
            dream = detach(dream, home, "dream", "run", dream["id"])
        return out(dream)
    if a == "organize":
        opts = DreamOptions(analyzer_model=args.model, organizer_model=args.model,
                            protect=protect_paths(args.protect), max_cost_usd=args.max_cost)
        dream = dreams.create(args.store, [], model=args.model, instructions=args.instructions,
                              options=opts, organize_only=True)
        if args.detach:
            return out(detach(dream, home, "dream", "run", dream["id"]))
        return run_now(dreams, dream["id"])
    if a == "run":
        return run_now(dreams, args.dream)
    if a == "run-chain":
        return run_chain_now(dreams, args.dreams, args.max_cost)
    if a == "prune-records":
        return out(dreams.prune_records(args.older_than_days, dry_run=args.dry_run))
    if a == "get":
        return out(dreams.get(args.dream))
    if a == "list":
        return out(dreams.list(include_archived=args.all, limit=args.limit))
    if a == "cancel":
        return out(dreams.cancel(args.dream))
    if a == "archive":
        return out(dreams.archive(args.dream))


def cmd_search(args, stores: Stores):
    store = stores.get(args.store)
    terms = [t.lower() for t in re.findall(r"\w+", args.query) if len(t) > 2]
    mount = Path(store["mount_path"])
    scored = []
    for file in mount.rglob("*.md"):
        text = file.read_text(encoding="utf-8", errors="replace").lower()
        score = sum(text.count(t) for t in terms) + 5 * sum(t in file.name.lower() for t in terms)
        if score:
            scored.append((score, "/" + file.relative_to(mount).as_posix()))
    return out([{"path": p, "score": s} for s, p in sorted(scored, reverse=True)[:args.limit]])


def cmd_inbox(args, paths) -> int:
    root = paths.home / "inbox"
    names = args.stores or (sorted(d.name for d in root.iterdir()
                                   if d.is_dir() and d.name[0] not in "_.")
                            if root.is_dir() else [])
    if args.action == "plan":
        box = Inbox(paths, progress=lambda m: print(m, file=sys.stderr),
                    protect=protect_paths(args.protect))
        out({name: box.plan_store(name) for name in names})
        return 0
    box = Inbox(paths, progress=lambda m: print(m, file=sys.stderr), model=args.model,
                parallel=args.parallel, protect=protect_paths(args.protect),
                max_cost=args.max_cost)
    ok = True
    for name in names:
        ok = box.run_store(name) and ok
    return 0 if ok else 1


def cmd_nightly(args, home: Path, stores: Stores, sessions: Sessions, dreams: Dreams):
    store = stores.get(args.store)
    key = args.state or store["slug"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", key):
        raise ValueError(f"--state must be a plain name, not {key!r}")
    state_file = home / f"nightly-{key}.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    started = datetime.now(UTC)
    since = parse_since(args.since) if args.since else (
        datetime.fromisoformat(state["last_run"]) if state.get("last_run")
        else started - timedelta(days=1))
    projects = [p.strip() for value in (args.project or []) for p in value.split(",")
                if p.strip()] or [None]
    excludes = [p.strip() for value in (args.exclude_project or []) for p in value.split(",")
                if p.strip()]
    recovered = [] if args.no_recover else dreams.recover_stale(store["id"])
    for r in recovered:
        print(f"stale dream {r['dream']} canceled"
              + (f", resumed as {r['resumed']}" if r["resumed"] else ""), file=sys.stderr)
    resumed = [r["resumed"] for r in recovered if r["resumed"]]
    taken = {sid for rid in resumed for i in dreams.get(rid)["inputs"]
             if i["type"] == "sessions" for sid in i["session_ids"]}
    new: list[str] = []
    sources = split_sources(args.source)
    globs = [s[len("text:"):] for s in sources if s.startswith("text:")]
    for source in [s for s in sources if not s.startswith("text:")]:
        for project in projects:
            result = sessions.import_source(source, since=since.timestamp(), project=project,
                                            exclude=excludes or None)
            new += [sid for sid in result["sessions"] if sid not in new and sid not in taken]
            label = f"{source} ({project})" if project else source
            print(f"{label}: {result['counts']}", file=sys.stderr)
    text_state = None
    if globs:
        # never DMS_HOME itself: inbox notes (dreamed by `dms inbox run`), memory files and
        # session copies are not note files
        own = glob.escape(str(home.resolve())) + "/*"
        text_ids, text_state, text_report = nightly_text(sessions, globs,
                                                         [*args.exclude_text, own],
                                                         state.get("text_files"), since)
        new += [sid for sid in text_ids if sid not in new and sid not in taken]
        print(f"text: {text_report}", file=sys.stderr)
    finished: list[dict] = []
    chain_ids = list(resumed)
    if new:
        opts = DreamOptions(analyzer_model=args.model, organizer_model=args.model,
                            parallel=args.parallel, organize_every=args.organize_every,
                            in_place=True, protect=protect_paths(args.protect))
        chain = dreams.create_chain(store["id"], new, model=args.model,
                                    instructions=args.instructions, options=opts)
        chain_ids += [d["id"] for d in chain]
    if chain_ids:
        finished = dreams.run_chain(chain_ids, progress=lambda m: print(m, file=sys.stderr),
                                    cancel_rest=True,  # the next night takes them again
                                    budget_usd=args.max_cost)
    results = [{k: d[k] for k in ("id", "status", "usage", "error")} for d in finished]
    done = all(d["status"] == "completed" for d in finished)
    state["last_run"] = (started if done else since).isoformat()
    if text_state is not None and done:
        state["text_files"] = text_state
    state_file.write_text(json.dumps(state, indent=1))
    result = {"since": iso(since), "sessions": len(new), "dreams": results}
    if globs:
        result["text"] = text_report
    if recovered:
        result["recovered"] = recovered
    if args.eval_questions and done and finished:
        try:
            result["eval"] = evaluate_file(
                stores.paths, stores, args.eval_questions,
                EvalOptions(model=args.model, default_store=store["id"]), runner=eval_runner)
        except Exception as exc:  # the night itself succeeded; report, do not fail it
            result["eval"] = {"error": f"{type(exc).__name__}: {exc}"}
    out(result)
    return 0 if done else 1


def trust_codex(project_dir: str | None) -> dict:
    """``dms install --codex --trust``: trust the dms hooks; errors are reported, not raised,
    because the hooks are written already."""
    from . import codex_trust
    try:
        return codex_trust.trust_dms_hooks(Path(project_dir) if project_dir else None)
    except (codex_trust.CodexError, OSError) as exc:
        return {"error": str(exc)}


def split_sources(value: str) -> list[str]:
    """``--source`` split at commas outside ``{...}``, so ``text:~/n/*.{md,txt}`` stays whole."""
    parts, depth, current = [], 0, ""
    for ch in value:
        depth += ch == "{"
        depth -= ch == "}" and depth > 0
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    parts.append(current)
    return [p.strip() for p in parts if p.strip()]


def nightly_text(sessions: Sessions, globs: list[str], excludes: list[str],
                 known: dict | None, since: datetime) -> tuple[list[str], dict, dict]:
    """The note files of ``text:<glob>`` sources that need dreaming tonight.

    ``known`` (``text_files`` in the state file) maps each file to the SHA-256 of the content
    the last completed night dreamed over; a file is taken when it is new or its content
    differs. On the first night (no ``known``) only files changed since ``since`` are
    taken and the rest count as known, as the window does for sessions. Returns the session
    ids to dream, the map to save once the night completes, and a report."""
    files = text_files(globs, excludes)
    digests = {str(f): file_digest(f) for f in files}
    if known is None:
        cutoff = since.timestamp()
        todo = [f for f in files if f.stat().st_mtime >= cutoff]
    else:
        todo = [f for f in files if known.get(str(f)) != digests[str(f)]]
    imported = sessions.import_text(todo)
    ids_ = [imported["sessions"][str(f)] for f in todo if str(f) in imported["sessions"]]
    for error in imported["errors"]:  # not dreamed: try again next night
        digests.pop(error["ref"], None)
    report = {"files": len(files), "changed": len(todo), "counts": imported["counts"]}
    if imported["errors"]:
        report["errors"] = imported["errors"]
    return ids_, digests, report


def cmd_eval(args, paths, stores: Stores):
    if args.action == "history":
        return out(Evaluator(paths, stores).history(args.store))
    if not args.questions:
        raise ValueError("dms eval needs --questions FILE")
    opts = EvalOptions(systems=[s.strip() for s in args.systems.split(",") if s.strip()],
                       runs=args.runs, parallel=args.parallel, model=args.model,
                       persona=args.persona, mcp_python=args.mcp_python,
                       store_map=parse_store_map(args.store_map))
    return out(evaluate_file(paths, stores, args.questions, opts, resume_file=args.resume,
                             out_file=args.out, runner=eval_runner))


def eval_runner(*args, **kwargs):
    """The agent call of ``dms eval``; tests replace it."""
    from .evaluate import run_claude
    return run_claude(*args, **kwargs)


def cmd_hook(args, paths, stores: Stores) -> int:
    """Hooks never block the agent: an error in session-start becomes a visible line in the
    session instead of a failed hook, and commit errors go to standard error only."""
    kind = args.kind.removeprefix("claude-")
    client = "claude" if args.kind.startswith("claude-") else args.client
    if kind == "permissions":
        out(claude_permissions(stores, parse_mounts(args.store)))
        return 0
    hook_input = sys.stdin.read() if not sys.stdin.isatty() else ""
    try:
        specs = args.store or routing.load(paths.home).select(
            payload_cwd(read_payload(hook_input)) or os.getcwd())
        mounts = parse_mounts(specs)
        if kind == "session-start":
            print(session_start(stores, mounts, client))
        else:
            print(commit(stores, mounts, hook_input, client))
    except Exception as exc:  # noqa: BLE001 - a hook must not stop the session
        message = f"Dream-Memory-Store: {type(exc).__name__}: {exc}"
        print(message, file=sys.stderr)
        print(session_start_output(client, "⚠️ " + message) if kind == "session-start"
              else "{}")
    return 0


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    paths = get_paths(Path(args.home) if args.home else None)
    stores, sessions = Stores(paths), Sessions(paths)
    try:
        if args.cmd == "store":
            cmd_store(args, stores)
        elif args.cmd == "memory":
            cmd_memory(args, stores)
        elif args.cmd == "version":
            cmd_version(args, stores)
        elif args.cmd == "session":
            cmd_session(args, sessions)
        elif args.cmd == "dream":
            return cmd_dream(args, Dreams(paths), paths.home) or 0
        elif args.cmd == "mount-note":
            specs = args.store or routing.load(paths.home).select(args.cwd or os.getcwd())
            if not specs:
                raise ValueError("no --store given and no route in mounts.json for this"
                                 " directory")
            print(mount_note(stores, parse_mounts(specs)))
        elif args.cmd == "routes":
            cwd = args.cwd or os.getcwd()
            out({"routes_file": str(routing.routes_path(paths.home)), "cwd": cwd,
                 "stores": routing.load(paths.home).select(cwd)})
        elif args.cmd == "hook":
            return cmd_hook(args, paths, stores)
        elif args.cmd == "git":
            repo = stores.repo(stores.get(args.store))
            extra = args.args[1:] if args.args[:1] == ["--"] else args.args
            proc = repo.git(*extra, check=False)
            sys.stdout.write(proc.stdout.decode("utf-8", "replace"))
            sys.stderr.write(proc.stderr.decode("utf-8", "replace"))
            return proc.returncode
        elif args.cmd == "search":
            cmd_search(args, stores)
        elif args.cmd == "conflicts":
            store = stores.get(args.store)
            found = conflicts(store["mount_path"])
            if args.count:
                print(len(found))
            else:
                out({"store": store["id"], "slug": store["slug"], "count": len(found),
                     "conflicts": found})
        elif args.cmd == "install":
            if args.uninstall and (args.store or args.routes):
                raise ValueError("--uninstall takes no --store or --routes")
            if args.routes and args.store:
                raise ValueError("give either --store or --routes")
            if args.trust and (args.target != "codex" or args.uninstall):
                raise ValueError("--trust works only with --codex, and not with --uninstall")
            specs = routing.load(paths.home).all_specs() if args.routes else args.store
            result = install(paths, stores, parse_mounts(specs), target=args.target,
                             settings=settings_path(args.scope, args.project_dir,
                                                    args.settings, args.target),
                             uninstall=args.uninstall, dry_run=args.dry_run,
                             routed=args.routes)
            if args.trust and not args.dry_run:
                result["trust"] = trust_codex(args.project_dir if args.scope == "project"
                                              else None)
                if not result["trust"].get("error") and not any(
                        h["trustStatus"] in ("untrusted", "modified")
                        for h in result["trust"]["hooks"]):
                    result.pop("next", None)
            out(result)
        elif args.cmd == "doctor":
            checks = doctor.run_checks(paths, stores)
            print(doctor.report(checks, as_json=args.json))
            return 1 if any(c.status == "fail" for c in checks) else 0
        elif args.cmd == "eval":
            cmd_eval(args, paths, stores)
        elif args.cmd == "inbox":
            return cmd_inbox(args, paths)
        elif args.cmd == "nightly":
            return cmd_nightly(args, paths.home, stores, sessions, Dreams(paths))
    except (StoreError, KeyError, ValueError) as exc:
        print(json.dumps({"error": {"type": getattr(exc, "code", type(exc).__name__),
                                    "message": str(exc)}}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

