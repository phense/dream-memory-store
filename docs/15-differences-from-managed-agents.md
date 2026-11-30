---
id: C-150
title: Differences from Claude Managed Agents
type: reference
doc_id: dms-docs
readers: [R1, R2]
status: drafted
version: 0.1.0
depends_on: []
assets: []
last_reviewed: unreviewed
summary: Where Dream-Memory-Store behaves like Claude Managed Agents memory stores, Dreams and the dreaming cookbook, where it differs, and why.
---

# Differences from Claude Managed Agents

## Overview

Dream-Memory-Store reproduces the memory stores and Dreams of Claude Managed Agents on a local
machine, following Anthropic's cookbook "Dreaming with a dynamic workflow" and its prompts.
The tables compare it with three upstream pages, read on 2026-11-30:

- Memory: <https://platform.claude.com/docs/en/managed-agents/memory>
- Dreams: <https://platform.claude.com/docs/en/managed-agents/dreams>
- Cookbook: <https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow>

Upstream statements below are limited to what those pages say. Upstream is a hosted, beta and
research-preview service and may have changed since.

## Dreams and the dreaming pipeline

| Topic | Upstream | Dream-Memory-Store | Why |
|---|---|---|---|
| Orchestration | In the [cookbook](https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow), a lead agent writes the workflow, starts it as a workflow run and reports; it reads no transcripts. | No lead agent. `dream.py` runs the same shape in Python: one analyzer per transcript, in groups, then the organizer. | The shape is fixed, so code produces it every time, spends no tokens and cannot deviate. |
| Models | Cookbook: Claude Sonnet 5.5 runs the lead agent, Claude Haiku 5.5 the analyzers and the organizer. [Dreams](https://platform.claude.com/docs/en/managed-agents/dreams): the model you choose runs the pipeline, from a list of supported models. | All agents run the `sonnet` alias, which Claude Code resolves to the newest Sonnet at run time. `--model` and `--organizer-model` override it; the ids actually used are recorded in `usage.models`. | One setting to maintain, and a new Sonnet release is used without a code change. |
| Account and runtime | Cookbook: an API key (`ANTHROPIC_API_KEY` or `ant auth login`) and Anthropic-hosted sessions with a sandbox. Dreams are billed at API token rates. | Each agent is a local `claude -p` process on the local Claude login or a `claude setup-token` token. `ANTHROPIC_API_KEY` is removed from the agents' environment unless `DMS_USE_API_KEY=1`. Stores are local directories. | Runs entirely on your machine with your Claude account; no hosted service. `usage.cost_usd_list_price` reports what the run would cost at list price. |
| Agent isolation | Cookbook: the dreaming session has no network access and no key. | Each agent loads no settings, hooks, plugins or MCP servers, saves no session, and has only `Read`, `Write`, `Edit`, `Glob` and `Grep`, each limited by path to the inputs and the output store. | The same containment on a machine that also holds your other work. |
| Output store | Dreams: the input store is never modified; the output is a new store. Cookbook: the dream updates your store in place. | New store by default; `--in-place` writes into the input store after tagging its git history `pre-dream/<id>`; `dms nightly` always runs in place. | Both upstream modes are useful: a reviewable copy for a first run, in place for nightly updates. |
| Organizer | Cookbook: the organizer runs once, after every analyzer has finished. | Once at the end by default. `--organize-every N` adds scoped passes during the run, limited to the memories changed since the last pass. | Later analyzers find fewer duplicates in long runs, as measured during the agentic-rag migration. |
| Transcripts | Cookbook: each finished session is exported and rendered as one text file; the analyzer reads it in full and is told never to copy secrets into memory. The page shows no cutting or masking at render time. | Same text layout. Tool results are cut to 3,000 characters, tool call inputs to 2,000, messages to 12,000 (head and tail kept); values that look like credentials are masked before the file is written. | Local sessions carry megabytes of tool output that cost tokens and rarely hold facts; masking keeps secrets out of the files on disk too. |
| Session inputs | Dreams: 1 to 100 Managed Agents sessions by id. Cookbook: exported Managed Agents sessions. | 1 to 100 sessions per dream, as upstream, from any registered source: Claude Code, Codex, Antigravity, ChatGPT and claude.ai exports, plain notes, the agentic-rag uploader spool and agentic-rag document exports. | The memory serves agents of several vendors on one machine. |
| More than 100 sessions | Dreams: one dream takes at most 100 sessions. | Each dream keeps the limit. As a local convenience, `dms dream create` and `dms nightly` split more sessions into a chain of dreams that run one after another: the first writes its output store (or the input store with `--in-place`), the later ones dream in place into that store. | A first import or a migration often has hundreds of sessions; the chain saves the bookkeeping between batches. |
| Instructions | Dreams: optional `instructions` steer the whole pipeline. | `--instructions` are wrapped as `<user_instructions>` preferences into the analyzer and organizer prompts, which tell the agents to apply them within their own rules. | The cookbook prompts stay unchanged. |
| Watching a run | Dreams: a running dream's `session_id` points at the session running the pipeline. | `session_id` stays null. Progress lines go to standard error; each agent's output is in `records/<dream>/logs/`. | No hosted session exists. |
| Errors | Dreams lists `timeout`, `internal_error`, `memory_store_org_limit_exceeded`, `input_memory_store_too_large`, `input_memory_store_unavailable`, `input_session_unavailable`. | `inputs_not_processed` (an analyzer failed or hit its time limit), `organizer_failed`, `internal_error`. | The local failure modes differ; a per-agent time limit replaces the run budget. |
| Usage | Dreams: `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`. | The same four, plus `cost_usd_list_price`, `agents`, `seconds`, `models` and `permission_denials`. | Cost and denials are what you check after a local run. |

## Memory stores

| Topic | Upstream | Dream-Memory-Store | Why |
|---|---|---|---|
| Mount location | [Memory](https://platform.claude.com/docs/en/managed-agents/memory): `/mnt/memory/<slug>/` inside the session sandbox. | `<DMS_HOME>/memory/<slug>/` on the local disk. The slug rule is the same. | No sandbox. |
| Mount note | Added to the system prompt automatically. | Printed by `dms mount-note` or delivered by the `dms hook claude-session-start` hook; other agents read it from their instruction files. | Each agent tool has its own way to add context. |
| Default access | `read_write`. | `read_only` when the mount specification names no access. | Stores change through dreams; a session that should write says so with `:read_write`. |
| Mount instructions | An `instructions` field per attached store, capped at 4,096 characters. | The text of a preload file (`store:access:/_pinned.md`) is used as instructions, cut at 4,096 characters with a marker. Free text instructions exist only in the Python API (`Mount.instructions`). | The cookbook suggests loading a small store file as instructions; the preload does that. |
| Version retention | Versions are kept 30 days; the recent versions of a live memory are always kept. | Kept until you run `dms version prune`, which by default deletes versions older than 30 days and keeps the 3 newest of each memory. | Local storage is cheap. |
| History | Versions through the API; no restore endpoint, roll back by writing old content back. | The same versions and the same rollback, plus a git repository per store with one commit per completed change and a `dream/<id>` tag per completed dream. Redaction rebuilds the git history. | Diff, blame and log with standard tools. |
| Archive | Makes a store read-only and prevents attaching it to new sessions. One-way. | One-way. The directory is protected and API writes are refused. `dms mount-note` does not check whether a store is archived. | Protection on disk is what an agent meets. |
| Lists | Paginated. | `dms memory list` returns every match; `dms dream list` caps at 100 like upstream. | Small local data. |

## Same as upstream

| Behavior | Value |
|---|---|
| Memories per store | 10,000; creating more fails, existing memories stay readable and editable. Locally, a sync that would pass the limit fails as a whole, so files an agent wrote stay unrecorded until the store shrinks. |
| Stores per session | 8. |
| Sessions per dream | 1 to 100. |
| Store directory name | Name lowercased, each non-alphanumeric run replaced by one hyphen. |
| Memory listing | `path_prefix` ends with `/` and matches whole segments; `depth` 0 or 1, other values refused. |
| Safe updates | `content_sha256` precondition. |
| Redaction | Keeps who changed what and when; the current head of a live memory cannot be redacted. |
| Dream lifecycle | `pending`, `running`, `completed`, `failed`, `canceled`; failed and canceled dreams keep partial output. |
| Cancel | Idempotent on a canceled dream; refused for `completed` or `failed`. |
| Dream archive | Only for terminal dreams; does not touch the output store; archived dreams are left out of lists by default. |
| Id shapes | `memstore_01…`, `memver_…`, `sesn_…`, `drm_01…`. |
| Agent access to memory | A directory read and written with ordinary file tools; see [decision 0001](decisions/0001-direct-file-access-not-mcp.md). |

The project's own record of these choices is in
[DMS-001](specs/DMS-001-dream-memory-store/spec.md#deliberate-differences-from-the-reference).
