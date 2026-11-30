---
feature: DMS-001
title: Plan
date: 2026-11-30
---

# DMS-001 Plan

## Architecture

```
dream_memory_store/
  config.py      DMS_HOME layout (dms.sqlite, memory/<slug>/, sessions/, records/)
  db.py          SQLite schema: stores, memories, versions, sessions, dreams
  store.py       memory-store API, versions, sync of direct writes, protect, clone, snapshot
  transcript.py  Transcript model, plain-text renderer, secret masking
  adapters/      claude-code, codex, agy, chatgpt, claude-ai, text, agentic-rag (spool, docs)
  sessions.py    session registry and import
  runner.py      one isolated `claude -p` agent (model alias, OAuth, path-scoped tools)
  dream.py       dream resource and pipeline (analyzers in groups, organizer, stub sweep)
  mount.py       mount note, Claude Code SessionStart hook, permission snippet
  cli.py         `dms`
  prompts/       cookbook prompts, unchanged (MIT)
```

- Stdlib only (Python ≥ 3.11). The only external program is the Claude Code CLI.
- Prompts are kept byte-identical to the cookbook; local paths are filled in at run time
  (`{mem_dir}`, `{run_preferences}`, `/mnt/session/uploads/` → the dream's inputs folder),
  so upstream prompt updates can be copied over.
- Concurrency: analyzers in one group run in parallel (default 4) on the shared store; the
  prompts' re-read and read-back rules handle overlap, as in the cookbook. `sync` runs
  between groups under a per-store file lock.
- Isolation of each agent: `--setting-sources ""`, `disableAllHooks`, `--strict-mcp-config`,
  `--disable-slash-commands`, `--no-session-persistence`, `--tools Read,Write,Edit,Glob,Grep`,
  path-scoped `--allowedTools`, `--permission-mode dontAsk`. Verified: writes or reads
  outside the store and inputs are refused.

## Migration of agentic-rag

1. Export `documents` (active) from Postgres as JSONL; export pins.
2. Import per domain with `agentic-rag-docs` (≈ 48 KB per note file, creation order).
3. Import the local uploader spool (windows never uploaded) with `agentic-rag-spool`.
4. One store per domain; seed `_pinned.md` from pins.
5. Dream in place in batches of ≤ 100 inputs, oldest first.
6. Before the full run, measure organizer frequency on one small domain.

## Verification

- Unit tests with a fake runner (no tokens).
- Real smoke run on the cookbook's 11 example transcripts.
- Comparison with agentic-rag on the same questions (accuracy, tokens, latency, resources).
