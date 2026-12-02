---
id: C-001
title: Documentation index
type: reference
doc_id: dms-docs
readers: [R1, R2]
status: drafted
version: 0.1.0
depends_on: []
assets: []
last_reviewed: unreviewed
summary: All chapters of the Dream-Memory-Store documentation with one line each, grouped into user guide, developer guide and reference.
---

# Documentation index

## Overview

The documentation describes Dream-Memory-Store 0.1.0. If you use Claude Code, Codex or
Antigravity and want your agents to keep a memory that improves with use, read the user
guide from chapter 01 to 03; that path ends with a finished dream and a mounted store. If you
want to change the code, start with chapter 11. The reference chapters are for looking things
up.

## User guide

| Chapter | What it covers |
|---|---|
| [01 What Dream-Memory-Store is](01-what-is-dream-memory-store.md) | What the project does, what it reproduces from Claude Managed Agents, and when it fits. |
| [02 The mental model: stores, sessions, dreams](02-mental-model.md) | The memory store, sessions and the dream, and how they connect, with the terms used everywhere else. |
| [03 Quick start: your first dream](03-quick-start.md) | Install, create a store, import sessions, run a dream and mount the result. |
| [04 Importing sessions from your agents](04-importing-sessions.md) | Bring in sessions from each supported source and choose which ones a dream reads. |
| [05 Running dreams](05-running-dreams.md) | Start, watch, cancel and review dreams; in-place and nightly runs; organizer passes; standing store rules; store inboxes with removal and correction notes; measuring answers with `dms eval`. |
| [06 Giving your agents the memory](06-mounting-memory.md) | Mount notes, Claude Code hooks and permissions, and the same for Codex and Antigravity. |
| [07 History, rollback and redaction](07-history-and-recovery.md) | Versions, the git history of a store, rolling back a memory and redacting text. |
| [08 Privacy, cost and agent isolation](08-privacy-cost-and-isolation.md) | What leaves your machine, what a dream costs, and what the dreaming agents may touch. |
| [09 Migrating from agentic-rag](09-migrating-from-agentic-rag.md) | Move the documents of an agentic-rag installation into stores, one per domain, with a resumable script. |
| [10 Troubleshooting](10-troubleshooting.md) | Symptoms, causes and fixes for failed imports, dreams and mounts. |

## Developer guide

| Chapter | What it covers |
|---|---|
| [11 Architecture](11-architecture.md) | Module responsibilities, the data flow of a dream, concurrency, and the reasons for the main design choices. |
| [12 Contributing](12-contributing.md) | Run the tests without spending tokens, the project's rules, and adding a session adapter with a test. |

## Reference

| Chapter | What it covers |
|---|---|
| [13 CLI reference](13-reference-cli.md) | Every `dms` command, option, default and exit code. |
| [14 Data layout and Python API reference](14-reference-data-and-python-api.md) | `DMS_HOME` files, the SQLite schema, ids, environment variables and the public Python classes. |
| [15 Differences from Claude Managed Agents](15-differences-from-managed-agents.md) | Where the project matches the upstream memory stores, Dreams and cookbook, where it differs, and why. |

## Decisions and specifications

| Document | What it covers |
|---|---|
| [docs/decisions/](decisions/) | Architecture decision records. [0001](decisions/0001-direct-file-access-not-mcp.md): agents read the store directly, not through MCP. |
| [docs/specs/DMS-001-dream-memory-store/](specs/DMS-001-dream-memory-store/) | The original [specification](specs/DMS-001-dream-memory-store/spec.md), [plan](specs/DMS-001-dream-memory-store/plan.md) and [tasks](specs/DMS-001-dream-memory-store/tasks.md). |
