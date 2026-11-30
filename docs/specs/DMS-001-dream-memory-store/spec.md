---
feature: DMS-001
title: Dream-Memory-Store – local memory stores with dreaming
status: implemented (0.1.0)
date: 2026-11-30
---

# DMS-001 Dream-Memory-Store

## Goal

A long-term memory for many parallel agent sessions that needs no running service, costs
little to run locally, and improves with use. It reimplements Anthropic's Claude Managed
Agents **memory stores** and **Dreams** on the local machine, following the cookbook
"Dreaming with a dynamic workflow" and its prompts (MIT).

## References

- https://platform.claude.com/docs/en/managed-agents/memory
- https://platform.claude.com/docs/en/managed-agents/dreams
- https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow
- https://github.com/anthropics/claude-cookbooks/blob/main/managed_agents/CMA_dreaming_with_a_dynamic_workflow.ipynb
- https://www.anthropic.com/research/components-of-agent-memory (2026-11-06)
- https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop (2026-10-22)

## Requirements

### Memory store (parity with the Managed Agents API)

- R1 A store has `id` (`memstore_…`), `name`, `description`; its mount directory name is
  the name slugified (lowercase, each non-alphanumeric run one hyphen).
- R2 Memories are addressed by path and id; create does not overwrite; update changes
  content and/or path; delete removes; list takes `path_prefix` (must end in `/`, whole
  segments) and `depth` 0 or 1.
- R3 Updates accept a `content_sha256` precondition and fail on mismatch.
- R4 Every change creates an immutable version (`memver_…`) with operation and actor;
  versions survive deletion; a version that is the live head cannot be redacted; redaction
  keeps the audit fields. Rollback = write an old version's content back.
- R5 Agents write the mount directly; `sync` records those writes as versions attributed
  to the writing session or dream step.
- R5a Each store has its own git repository outside the mount (`git/<slug>.git`), managed
  only by the system: one commit per completed change (API write, analyzer group,
  organizer pass, stub sweep, session end of a read_write mount), author = actor, body =
  the agents' own summaries; completed dreams are tagged `dream/<id>`; empty changes make
  no commit; a git failure never fails a write; redaction rebuilds the history from the
  versions so redacted text leaves git too.
- R6 Access `read_only` is enforced at filesystem level; archive is one-way read-only.
- R7 At most 10,000 memories per store; at most 8 stores per session; mount instructions
  at most 4,096 characters.

### Sessions

- R8 Sessions from Claude Code, Codex, Antigravity, ChatGPT export, claude.ai export, plain
  notes, and agentic-rag (uploader spool and document export) are imported into one
  registry and rendered to the cookbook's plain-text transcript format.
- R9 Rendering masks obvious secrets and cuts very long tool results and messages to head
  and tail.

### Dreams (parity with the Dreams API, adapted)

- R10 A dream takes one memory store and 1–100 sessions, optional `instructions`, and a
  model; it has status `pending → running → completed | failed | canceled`, `outputs`,
  `usage`, `error`, `archived_at`; cancel and archive follow the API rules.
- R11 By default the input store is never modified; the output is a new store. `in_place`
  updates the input store after a snapshot (the cookbook's nightly mode).
- R12 Pipeline: one analyzer per transcript in groups (default 20), then one organizer;
  placeholder files (`MOVED TO [[slug]]`) are removed afterwards; every transcript must be
  analyzed and the organizer must finish, else the dream fails and keeps partial output.
- R13 All dreaming agents run on the newest Sonnet (`sonnet` alias, resolved at run time)
  through the local Claude account, without an API key.
- R14 Dreaming agents are isolated: no user settings, hooks, plugins, MCP servers or
  session persistence; file tools only; reads limited to the inputs and the output store,
  writes limited to the output store.
- R15 Optional scoped organizer passes after every N changed pages.
- R16 A nightly command imports sessions changed since the last run and dreams over them in
  place; a failed night keeps its window.

## Deliberate differences from the reference

| Reference | Here | Why |
|---|---|---|
| Lead agent writes and starts a workflow | Deterministic Python orchestration | Same shape, no tokens, cannot deviate (fold-subagents advice) |
| Analyzer and organizer on Haiku 5.5, lead on Sonnet 5.5 | All on the newest Sonnet | Requested; alias keeps it current |
| API key, Anthropic-hosted sandbox | Local Claude account, local directories | Runs only locally |
| Versions kept 30 days | Kept until pruned (`dms version prune`) | Local storage is cheap |
| Versions only via the API | Versions plus a git repository per store | Requested; standard tooling for diff, blame, history |
| Organizer once at the end | Optional scoped passes every N pages | Measured in the migration |
| Full transcripts | Tool results cut to head/tail, secrets masked | Local sessions carry MBs of tool output |

## Out of scope

MCP server for memory access (see decision 0001), semantic search, multi-machine sync.
