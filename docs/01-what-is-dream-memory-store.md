---
id: C-010
title: What Dream-Memory-Store is
type: concept
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: []
assets: []
last_reviewed: unreviewed
summary: What Dream-Memory-Store does for agents that start every session with no memory, how it relates to Claude Managed Agents, and what it leaves out.
---

# What Dream-Memory-Store is

Dream-Memory-Store gives your coding agents a long-term memory. It keeps what Claude Code,
Codex or Antigravity learned in earlier sessions as small linked Markdown files, and it
improves those files from time to time by having Claude read your past sessions again.
Each new session starts by reading the files, so it does not have to rediscover what an
earlier one already found out.

The project is a local reimplementation of two features of
[Claude Managed Agents](https://platform.claude.com/docs/en/managed-agents/memory), Anthropic's
hosted agent platform: memory stores and
[dreams](https://platform.claude.com/docs/en/managed-agents/dreams). It runs on your own
machine, needs no service between sessions and no API key, and uses the Claude Code login you
already have.

## In everyday terms

Think of a team that keeps a shared binder. During the day everyone reads the binder and
some people add a sheet. At night an editor goes through the day's meeting
recordings, checks the binder against what was actually said, adds what is missing, merges
sheets that cover the same thing, and updates the table of contents. The next morning the
binder is more accurate than it was the day before, and nobody had to stop working to tidy
it.

The analogy stops at the editor. In Dream-Memory-Store the editing is done by several
Claude agents, one per recorded session, followed by one agent that tidies the result. They
work from transcripts, not from memory of the day, and every change they make is recorded,
so you can see who changed which file and undo it.

## How it works

Three pieces do the work. [The mental model](02-mental-model.md) explains each of them in
more detail.

1. A **memory store** (store for short) is a directory of small Markdown files with a table
   of contents, `_index.md`. Your agents read it with the file tools they already have:
   Read, Glob and Grep. There is no search server and no MCP server in between; the
   reasoning is in [decision 0001](decisions/0001-direct-file-access-not-mcp.md).
2. A **session** is one transcript of earlier agent work. `dms session import` reads
   transcripts from Claude Code, Codex, Antigravity, ChatGPT and claude.ai exports, plain
   notes, and agentic-rag, and turns each one into the same plain-text format.
3. A **dream** reads one store and 1 to 100 sessions and writes an improved store. One
   Claude agent per session compares the transcript with the store and adds or corrects
   facts. A final agent merges duplicates, fixes links, marks contradictions and rebuilds
   `_index.md`.

The agents that do the dreaming run as `claude -p --model sonnet`. The `sonnet` alias always
resolves to the newest Sonnet model, so a new release is used without a change to the
project. They use your local Claude Code login. On a subscription, a dream counts against
your plan usage instead of being billed per token.

The orchestration follows Anthropic's cookbook
[Dreaming with a dynamic workflow](https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow),
and the prompts of its analyzer and organizer agents are the cookbook's, unchanged (MIT
license). The cookbook's lead agent, which writes and starts the workflow, is replaced here
by plain Python code. That code spends no tokens and always runs the same steps.

## Why it matters to you

- **Your agents get better with use.** What one session learned reaches the next one
  through the store, and dreams correct the store with hindsight.
- **You run nothing in the background.** A store is a directory; a dream is a command you
  start by hand or from cron. Between dreams there is no process to keep alive.
- **Any agent that can read files can use a store.** Claude Code gets it through a
  SessionStart hook; Codex and Antigravity read the same text from their instruction files.
  See [Giving your agents the memory](06-mounting-memory.md).
- **Your data stays in one directory on your machine.** Stores, sessions and dream records
  live under `~/.local/share/dream-memory-store` by default. During a dream, the transcripts
  and the store are sent to Claude, as in any Claude Code session.
  [Privacy, cost and agent isolation](08-privacy-cost-and-isolation.md) covers what leaves
  the machine and how the dreaming agents are fenced in.
- **Every change can be traced and undone.** Each change to a store is recorded with who
  made it, and each store has its own git history. See
  [History, rollback and redaction](07-history-and-recovery.md).

Some things are deliberately missing. Agents find files with grep and the index, not with
semantic search, so a synonym the store does not use can be missed. Stores do not
synchronize between machines. [Differences from Claude Managed Agents](15-differences-from-managed-agents.md)
lists every point where the local version behaves differently from the hosted one.

## Related terms

- [The mental model: stores, sessions, dreams](02-mental-model.md): memory store, memory,
  session, dream, analyzer, organizer, mount.
- [Quick start: your first dream](03-quick-start.md): the shortest path from installation to a
  dreamed store.
- Glossary: [`docs/writing/dms-docs/glossary.md`](writing/dms-docs/glossary.md).
