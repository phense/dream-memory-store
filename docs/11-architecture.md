---
id: C-110
title: Architecture
type: concept
doc_id: dms-docs
readers: [R2]
status: drafted
version: 0.1.0
depends_on: [C-020]
assets: [A-003]
last_reviewed: unreviewed
summary: How the modules divide the work, how data moves through a dream, how concurrent writers stay safe, and why the design uses Python orchestration, direct file access and a git mirror.
---

# Architecture

This chapter is for contributors. It explains which module owns what, what happens to the
data during a dream, and the reasons behind the main design choices. It assumes you know the
terms from [The mental model: stores, sessions, dreams](02-mental-model.md).

## In everyday terms

Think of a newsroom archive. Reporters (the analyzers) each read one interview and update
the shared folders of notes. An editor (the organizer) tidies the folders when the reporters
are done. A clerk hands out the interviews, waits for each round to finish and logs who
changed which folder. In Dream-Memory-Store the clerk is ordinary Python code, the folders are
a memory store on disk, and the log is the version table plus a git history.

The picture stops fitting in one place: the reporters never talk to each other. An analyzer
sees another analyzer's work only through the files it finds in the store.

## How it works

### Modules

```mermaid
graph LR
    cli[cli.py] --> dream[dream.py]
    cli --> sessions[sessions.py]
    cli --> store[store.py]
    cli --> mount[mount.py]
    cli --> routes[routes.py]
    dream --> runner[runner.py]
    dream --> store
    dream --> sessions
    dream --> prompts[prompts/]
    mount --> store
    sessions --> adapters[adapters/]
    sessions --> transcript[transcript.py]
    adapters --> transcript
    store --> db[db.py]
    store --> gitrepo[gitrepo.py]
    sessions --> db
    dream --> db
```

*The CLI drives dreams, sessions and stores; stores persist to SQLite and git.*

| Module | Responsibility |
|---|---|
| `config.py` | The `DMS_HOME` layout (`Paths`) and creating its directories with private modes. |
| `ids.py` | Ids shaped like the Managed Agents ones (`memstore_01…`) and UTC timestamps. |
| `db.py` | The SQLite schema and the connection settings (WAL, foreign keys, 60-second busy timeout). |
| `store.py` | The memory-store API: memories by id and path, versions, `sync` of direct writes, protection, clone, snapshot, the 10,000-memory limit, and when to commit. |
| `gitrepo.py` | One git repository per store, outside the store's directory: commits, tags, log, and the rebuild from recorded changes. |
| `transcript.py` | The `Transcript` model and the renderer that writes the plain-text transcript format, cuts long texts and masks secrets. |
| `adapters/` | One module per source; each turns its tool's files into `Transcript` objects. `adapters/__init__.py` registers them. |
| `sessions.py` | The session registry: import, render once, store under `sessions/<id>.txt`, update in place when the text changed. |
| `runner.py` | Runs one agent as an isolated `claude -p` process and returns its result, usage and cost. |
| `dream.py` | The dream resource (create, get, list, cancel, archive) and the pipeline that runs analyzers and organizer passes. |
| `instructions.py` | Standing rules per store (`DMS_HOME/instructions/<slug>.md`), passed to every dream of the store as `<store_rules>`, and each store's inbox instruction (`<slug>.inbox.md`). |
| `inbox.py` | `dms inbox`: plain notes from `DMS_HOME/inbox/<slug>/` dreamed in place, `action: remove` notes applied without a model behind a `pre-inbox/` tag, `action: correct` notes dreamed one per dream and each checked against its own targets; notes that name a fixed file are rejected, and a store's stale dreams are recovered before its notes are read. |
| `mount.py` | The mount note, the hook payloads and outputs of Claude Code, Codex and Antigravity, and the Claude Code permission snippet. |
| `routes.py` | `DMS_HOME/mounts.json`: which stores a session gets, chosen by its working directory. |
| `install.py` | `dms install --claude`, `--codex` and `--agy`: merges the hooks (and for Claude Code the permission rules) into the client's settings or hooks file and removes them again. |
| `doctor.py` | `dms doctor`: checks the Claude CLI, login, git, disk space, every store, `mounts.json` and stale dreams. |
| `evaluate.py` | `dms eval`: isolated agents answer a questions file from the stores (and optionally agentic-rag), a judge scores them, and each run is appended to `eval/history.jsonl`. |
| `cli.py` | The `dms` command line, including `nightly`. |
| `prompts/` | Anthropic's cookbook prompts, unchanged. `analyzer_system.md` and `organizer_system.md` are used; `lead_system.md` and `work_request.md` ship for reference and are not loaded. |

Two scripts sit outside the package: `scripts/migrate_agentic_rag.py` (see
[Migrating from agentic-rag](09-migrating-from-agentic-rag.md)) and `scripts/eval/compare.py`,
a wrapper that runs `dms eval` from a checkout.

### Data flow of a dream

`Dreams.run` works through these stages in order. The sequence diagram in
[Running dreams](05-running-dreams.md) shows the same order.

1. **Prepare.** The dream must be `pending`. It turns `running`, records its process id and
   installs a SIGTERM handler, so `dms dream cancel` from another process can stop it.
2. **Choose the output.** With `in_place`, the input store is the output: a `sync` with actor
   `external` records direct edits, and the resulting HEAD is tagged `pre-dream/<dream>`;
   `report.restore_point` names the tag, its commit and its change. Without git, or without
   a first commit, the files are copied to `records/<dream>/store-before/` instead.
   Otherwise `Stores.clone` creates a new store with the files and the git history. The
   output store is made writable. A later dream of a chain (`create_chain`, for more than 100
   sessions) carries `chain_into` and first replaces its input store with the first dream's
   output store, then continues in place.
3. **Copy the inputs.** Each session's transcript is copied to
   `records/<dream>/inputs/<NNN>-<session>.txt` with mode `0400`; the folder gets `0500`.
4. **Fill the prompts.** `{mem_dir}` becomes the output directory, `{run_preferences}` the
   dream's instructions wrapped in `<user_instructions>`, and the cookbook path
   `/mnt/session/uploads/` the inputs folder.
5. **Analyze in groups.** Transcripts are split into groups of `group_size`. Within a group,
   up to `parallel` analyzers run at once, each on one transcript. When a group is done, one
   `sync` records everything it wrote as one change with actor `<dream>:analyzers:group<n>`;
   the analyzers' summaries become the commit body.
6. **Organize.** If `organize_every` is set and enough memories changed, a scoped organizer
   pass tidies only those memories, the files they link to and their duplicates. After the last
   group, the final organizer pass tidies the whole store. Each pass is synced as one change.
7. **Finish.** Stub files (`MOVED TO [[…]]`) are deleted and synced. Entries in `_index.md`
   are counted. The dream is `completed` only if every transcript was analyzed and the final
   organizer finished. In every case the remaining agents are stopped, a last sync with actor
   `<dream>:final` runs and the output store gets back the protection it had before. A completed
   dream gets the git tag `dream/<id>`. Unless `keep_inputs` is set, `records/<dream>/inputs/`
   is deleted; `report.json` is written.

A failed or canceled dream keeps its partial output, as in the Dreams API.

### Agent isolation

`runner.run_agent` starts `claude -p` with no setting sources, hooks disabled, a strict
empty MCP configuration, slash commands off and no session persistence. The agent gets the
file tools `Read`, `Write`, `Edit`, `Glob` and `Grep` and nothing else. Every tool use must
match a path-scoped allow rule (`Write(//<store>/**)` and so on), and `--permission-mode
dontAsk` refuses everything else without asking. Analyzers may write the output store and
read the inputs folder; organizers may only touch the output store. `ANTHROPIC_API_KEY` is
removed from the agent's environment unless `DMS_USE_API_KEY=1`, so the local Claude login
pays. Because the agents load no hooks and save no session, a dream never records itself as
a new session to dream over later.

### Concurrency

Three arrangements decide how parallel writers share a store and the database.

| Mechanism | Protects | Used by |
|---|---|---|
| Per-store `flock` on `locks/<store-id>.lock` | The step from files on disk to recorded versions and a commit. Works across processes. | Every memory-API write, `sync`, redaction and `git-rebuild`. |
| Shared store, no lock, during analysis | Nothing in code: analyzers of one group write the same directory at the same time. | The cookbook prompts handle overlap: re-read a file before changing it, read it back afterwards, link related files instead of merging them. Only the organizer, which runs alone, merges and renames. |
| `threading.RLock` in `Dreams` | The one SQLite connection a `Dreams` object shares with its analyzer threads (opened with `check_same_thread=False`). | Reading and updating the dream row, adding usage, the set of running agent processes. |

Between processes, SQLite's WAL mode and a 60-second busy timeout let a dream, a session hook
and the command line use the database at the same time. Writes that must be atomic use
`begin immediate`.

A memory-API write first syncs, under the lock, whatever changed on disk since the last
sync, with actor `external`. That keeps direct edits and API writes in separate versions. The
flip side: a sync records every change since the previous sync under its own actor. If a
session hook syncs an in-place store while a dream is between groups, the session becomes
the actor of the analyzers' writes.

### Git mirror

The `versions` table in SQLite is the record the API serves. Each store's git repository at
`git/<slug>.git` mirrors it. The work tree is the store's directory, but the repository lives
outside it, so agents never meet `.git` in their Glob or Grep results and protection of the
directory is unaffected.

Nobody commits by hand. `Stores` commits when a unit of change is complete: each memory-API
write, each `sync` that found changes, each analyzer group, organizer pass, stub sweep and
session end of a `read_write` mount. The author is the actor, the committer is
`Dream-Memory-Store`. Empty changes make no commit. A git error is printed as a warning and
never fails the write; the next commit stages the whole directory and catches up.

Redaction cannot be done in git with ordinary commits, because the old text stays in earlier
commits. So `redact_version` rebuilds the repository from the versions table. It groups the
versions by change, writes a `git fast-import` stream into a fresh repository with each
change's subject, body, author and timestamp, replaces redacted content with
`[redacted <version> at <time>]`, re-creates the `dream/<id>` tags of completed dreams and
the `pre-dream/<id>` tags of in-place dreams, and swaps the fresh repository in for the old
one. A `dream/` tag goes on the last change created at or before the dream ended. A
`pre-dream/` tag goes on the change recorded in the dream's `report.restore_point`, or, if
that change is gone, on the last change created at or before the dream started. `dms store git-rebuild` runs the same rebuild
on demand, for example for stores created before git history existed.

A store can be shared through a git remote (`origin`, URL in the store's metadata). The hub
that dreams pushes `main` and its tags; other machines fetch and fast-forward their copy,
then `sync` with actor `pull:<url>`. After the fast-forward the work tree equals the new
HEAD, so the sync writes versions but `commit` finds nothing to commit, and the change gets
the pulled HEAD as its `commit_sha`. A copy's history stays identical to the hub's. Pulls
refuse anything but a fast-forward, which is why only one machine may dream into a store.

## Design decisions

**Deterministic orchestration instead of a lead agent.** In the cookbook, a lead agent writes
a workflow script, starts it and reports counts; it reads no transcripts. That task has one
correct shape: one analyzer per transcript, in groups, then the organizer. Python code in
`dream.py` produces that shape every time, spends no tokens and cannot deviate from it. The
analyzer and organizer prompts stay the cookbook's own. The project's reasoning follows
Anthropic's article on
[folding subagents into the main agent loop](https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop).

**Direct file access instead of MCP.** In Managed Agents a store is mounted as a directory
and the agent uses its normal file tools. Dream-Memory-Store does the same with a local
directory, so no service has to run and every agent that can read files can use a store.
Decision record: [0001 – Agents read the memory store directly, not through MCP](decisions/0001-direct-file-access-not-mcp.md).

**SQLite as the record, git as the mirror.** The version table supports what the Managed
Agents API defines: addressing by id, preconditions, redaction that keeps the audit fields.
Git adds diff, blame and log with tools people already know. Keeping SQLite authoritative
means git can always be rebuilt from it, which is how redaction removes text from history.

**Prompts unchanged, adaptations in code.** The prompts are byte-identical to the cookbook,
and the local paths are filled in at run time. Upstream prompt updates can be copied over
without merging. [Contributing](12-contributing.md) explains the rule.

## Why it matters to you

- A change to the pipeline belongs in `dream.py`, a new source in `adapters/`, and any change
  to what agents may touch in `runner.py`, where the permission rules are the security
  boundary.
- Anything that writes a store must go through `Stores` or end with `Stores.sync`, or the
  change has no version and no commit until the next sync claims it.
- Tests can replace the runner, so the whole pipeline runs without a model call.

## Related terms

Memory store, mount, session, dream, analyzer, organizer, organizer pass, in place, version,
change, actor, sync, redaction, `_index.md` and DMS_HOME are introduced in
[The mental model](02-mental-model.md#related-terms) and
[History, rollback and redaction](07-history-and-recovery.md). Exact files, tables and signatures:
[Data layout and Python API reference](14-reference-data-and-python-api.md). Specification
and plan: [DMS-001](specs/DMS-001-dream-memory-store/spec.md).
