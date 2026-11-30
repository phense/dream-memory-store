# 0001 – Agents read the memory store directly, not through MCP

Date: 2026-11-30 · Status: accepted

## Question

Do sessions need an MCP server to reach the memory store, or do they read the wiki
directly?

## What the reference says

The Managed Agents memory documentation answers it: *"When you attach a store to a session,
it is mounted as a directory inside the session's sandbox. The agent reads and writes it
with the same file tools it uses for the rest of the filesystem, and a note describing each
mount is automatically added to the system prompt."* On self-hosted sandboxes the store is
downloaded into the sandbox and kept in sync. The cookbook's reader agent holds only
`read`, `glob` and `grep`. Anthropic's research post on agent memory reports that a
Claude-maintained wiki plus search beat search alone (61 % vs 53 %), and the October 2026
article on folding subagents asks for reference material to sit behind a lookup tool or as
files, not be pasted in by code.

## Decision

Direct file access. A store is a directory; sessions get a mount note (name, path, access,
description, instructions) through a SessionStart hook or their instruction file, plus
read access to the path. Read-only access is enforced by file modes (0444/0555) and, for
Claude Code, by deny rules.

## Consequences

- Nothing to run between sessions: no service, no port, no embeddings, no database server.
- Every agent that can read files can use the store (Claude Code, Codex, Antigravity).
- Search is grep over small linked Markdown files plus `_index.md`; no semantic matching.
  Synonym misses are the known cost; the wiki's index and links are meant to offset them.
- The API layer (`dms memory ...`, versions, redaction) exists for people and scripts, not
  for agents; the agents' direct writes are recorded as versions by `sync`.
- An MCP wrapper stays possible later for clients without file access (for example a
  hosted chat), but it is not needed for any client in use today.
