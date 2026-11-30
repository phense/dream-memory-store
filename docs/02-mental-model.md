---
id: C-020
title: "The mental model: stores, sessions, dreams"
type: concept
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-010]
assets: [A-001]
last_reviewed: unreviewed
summary: How memory stores, sessions, dreams and mounts fit together, which agent does what during a dream, and what that means for how you use a store.
---

# The mental model: stores, sessions, dreams

This chapter explains the four objects you work with: the memory store, the session, the
dream and the mount. Once you know how they connect, every `dms` command maps onto one of
them.

## In everyday terms

Picture a library with one reading room. Visitors (your agents) come in, look up the
catalogue (`_index.md`), and read the shelves (the memories). Some visitors may also add
sheets to a shelf. Every visit is recorded on tape (a session). From time to time a team of
librarians (a dream) plays back a stack of those tapes: one librarian per tape adds what was
learned to the shelves, and a head librarian then tidies the shelves and rewrites the
catalogue.

The analogy has one important limit. A real library has one copy of each shelf. A dream
normally works on a copy of the store and leaves the original untouched, so you can compare
the two before you switch your agents over.

## How it works

The diagram shows the path from your agents' work back to your agents.

```mermaid
flowchart LR
    subgraph sources["Sources"]
        cc["claude-code"]
        cx["codex"]
        ag["agy"]
        ex["chatgpt, claude-ai,<br/>text, agentic-rag"]
    end
    reg["Session registry<br/>(one text file per session)"]
    subgraph dream["Dream"]
        an["Analyzers<br/>one per session, in groups"]
        org["Organizer<br/>duplicates, links, index"]
        an --> org
    end
    store["Memory store<br/>Markdown files + _index.md<br/>versions + git history"]
    note["Mount note"]
    agents["Agents<br/>Claude Code, Codex, Antigravity"]

    sources -->|dms session import| reg
    reg -->|1 to 100 sessions| dream
    store -->|read| dream
    dream -->|write| store
    store --> note
    note -->|session start| agents
    agents -.->|new transcripts| sources
```

*Alt text: Sessions from several agents feed a dream that improves a memory store, which
agents then read as a directory.*

### Memory store and memories

A **memory store** is a named directory of small Markdown files. Each file is one
**memory**, addressed by its path inside the store (for example `/tools/pytest.md`) and by
an id that starts with `mem_`. A store has at most 10,000 memories.

The file `_index.md` at the top of the store is the table of contents: one line per memory,
grouped by topic, each line a `[[link]]` with one sentence on what the file covers. Agents
read it first and then open only the files they need. Memories link to each other the same
way, so an agent can follow a topic from one file to the next.

When a store grows, its index grows with it, and an index of a few hundred entries costs an
agent more to read than the answer it is looking for. Once the root `_index.md` passes
20 KB, the final organizer pass of the next dream is asked to give the index levels: the root
becomes a short list of groups, and each group gets its own `<group>/_index.md` with one line
per file. Which groups make sense is the organizer's decision, not a fixed layout.

Alongside the files, the store keeps records you do not see in the directory: a version for
every change, with who made it, and a git repository with one commit per completed change.
[History, rollback and redaction](07-history-and-recovery.md) explains them.

### Session

A **session** is one transcript of earlier work, imported with `dms session import`. Each
kind of transcript has its own **source**, for example `claude-code` for Claude Code
sessions or `text` for plain notes. Whatever the source, the import writes the session as
one plain-text file in the format the cookbook's prompts expect: who said what, which tools
the agent called and what came back. Very long tool results and messages are shortened to
their beginning and end, and values that look like passwords, tokens or keys are replaced by
`[REDACTED]` before the file is written.

Each session gets an id that starts with `sesn_`. Importing the same transcript again keeps
that id and updates the text if it changed. [Importing sessions](04-importing-sessions.md)
covers the sources.

### Dream

A **dream** takes one store and 1 to 100 sessions. Two kinds of Claude agent do the work:

- An **analyzer** reads one session in full, finds the memories on the same topic, checks
  them against what the transcript shows, corrects what the transcript contradicts and adds
  what is new. Analyzers run in groups (20 sessions per group by default, 4 at a time), all
  writing into the same store, so they are told to re-read a file just before they change
  it.
- The **organizer** runs after the analyzers. It merges duplicates that parallel analyzers
  created, gives every memory a frontmatter block with its name and a description,
  repoints links, marks statements that
  contradict each other as `CONFLICT`, splits files over 100 KB and makes `_index.md`
  complete. It may not invent or delete facts.

By default the dream copies the input store to a new output store and writes only there,
as the hosted [Dreams API](https://platform.claude.com/docs/en/managed-agents/dreams) does.
With `--in-place` it tags the store's git history `pre-dream/<id>` and then writes into the
input store itself, the way the cookbook's nightly run does. After each analyzer group and each organizer run the
changes are recorded and committed, so you can follow the dream step by step in the store's
history. [Running dreams](05-running-dreams.md) shows the full sequence.

### Mount

A **mount** is the store's directory as an agent sees it, with access `read_only` or
`read_write`. The agent learns about it from the **mount note**: a short text with the
store's name, path, access and instructions, which a SessionStart hook or an instruction file
puts into the agent's context. With `read_only`, which is the default, the mount note tells
the agent not to write, Claude Code can be given deny rules for the directory, and
`dms store protect` can also write-protect the files on disk. The agent's knowledge then reaches
the store only through dreams. With
`read_write`, the agent may write memories directly, and a hook records what it wrote when
the session ends. [Giving your agents the memory](06-mounting-memory.md) sets this up.

## Why it matters to you

- **Sessions are the raw material.** A dream can only learn what is in the transcripts you
  give it. Import the sessions that did real work on a topic, and leave out the ones you do
  not want remembered.
- **The store is plain files.** You can open, grep and diff it like any other directory.
  If you edit a file by hand, run `dms store sync <store>` afterwards. The change is then
  recorded as a version with the actor `manual`.
- **A default dream is safe to try.** It never changes its input store. You look at the
  output, then mount it or delete it.
- **Read-only is the normal mount.** Agents read the store during their work, and dreams
  write it afterwards with hindsight. Use `read_write` only when a session should record
  something right away.
- **Cost grows with the number and length of sessions.** Every session is read in full by
  its own analyzer. Start with a few sessions and scale up.

## Related terms

- Glossary entries: memory store, memory, session, source, dream, analyzer, organizer,
  mount, mount note, `_index.md` in [`glossary.md`](writing/dms-docs/glossary.md).
- Next: [Quick start: your first dream](03-quick-start.md).
- Reference: [CLI reference](13-reference-cli.md),
  [Data layout and Python API reference](14-reference-data-and-python-api.md).
