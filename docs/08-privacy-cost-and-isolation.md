---
id: C-080
title: Privacy, cost and agent isolation
type: concept
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-050]
assets: []
last_reviewed: unreviewed
summary: Where your session text and memories are stored and copied, what leaves the machine, how dream agents are fenced in, and what drives the cost of a dream.
---

# Privacy, cost and agent isolation

A dream hands your session transcripts to several Claude agents and lets them write files on
your machine. This chapter explains what those agents can reach, which copies of your data
exist afterwards, and what you pay for the work.

## In everyday terms

Think of a dream as hiring a few note-takers for an afternoon. You give each of them a
photocopy of one meeting's minutes, locked in a clear folder so they cannot write on it, and
a key to exactly one room: the archive they are tidying. They may not use the phone or leave
the building, and they bill you by the page they read and write.

The picture stops where computers differ from people: the note-takers are processes that run
under your own user account, and the locks are permission rules and file modes, not walls. The
sections below say exactly which locks exist.

## How it works

### Where your data lives

Everything stays in one data directory, `DMS_HOME` (default
`~/.local/share/dream-memory-store`):

| Path | What it holds | Access |
|---|---|---|
| `dms.sqlite` | stores, memories, versions with full content, sessions, dreams | inside `DMS_HOME` (`0700`) |
| `memory/<slug>/` | the store directories your agents read | normal file modes; `0444`/`0555` when protected |
| `sessions/<id>.txt` | every imported transcript, rendered as text | folder `0700`, files `0600` |
| `records/<dream>/` | agent logs and report; while the dream runs (or with `--keep-inputs`) its copied inputs; a `store-before` copy of the store only for in-place dreams without git history | folder `0700`, logs `0600` |
| `git/<slug>.git` | each store's git history | folder `0700` |

Session text therefore exists in up to four places: `sessions/`; the `inputs/` of a dream that
used the session, while the dream runs, and afterwards only if it ran with `--keep-inputs` or
was killed before it ended; the agent logs in `records/<dream>/logs/` (each holds the agent's
task message and its final reply); and, as far as the agents copied facts out of it, the
store and its versions and git history. [Redacting a version](07-history-and-recovery.md) cleans the
version records and git, not the other places.

### What is cleaned before it is stored

When a session is imported, the transcript is rendered to text and two things happen before
it is written to disk:

- Values that look like credentials are replaced with `[REDACTED]`: private key blocks,
  `sk-…` keys, GitHub and Slack tokens, AWS access key ids, JSON Web Tokens, and the value
  after words such as `password`, `secret`, `token`, `api_key` or `client_secret` followed by
  `:` or `=`.
- Long parts are cut to a head and a tail: tool results to 3,000 characters, tool call inputs
  to 2,000, messages to 12,000. A marker such as `[... 41200 characters left out ...]` shows
  where.

The masking works on patterns. A password written in a sentence without `password:` in front
of it passes through. The analyzer prompt adds a second line of defense: it tells the agents
never to copy secrets into memory and to name a credential ("the deploy token") instead.

### What leaves your machine

The dream agents are Claude Code processes. Everything they read, the transcripts and the
store files, goes to Anthropic as part of the model calls, exactly as in any Claude Code
session. `dms` sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` for them, so Claude Code
sends nothing beyond the model traffic it needs.

`dms store push` sends a store's whole git history, every version that was not redacted, to
the remote you set with `dms store remote`. Nothing is pushed unless you run it.

Agents you give a mount to send what they read from the store to their own model provider:
Claude Code to Anthropic, Codex to OpenAI, and so on. The mount note, including the preloaded
`_pinned.md`, is part of every such session's context.

### How dream agents are fenced in

Each dream agent is one `claude -p` process started with these settings:

| Setting | Effect |
|---|---|
| `--setting-sources ""` | your user and project settings files are not loaded |
| `--settings '{"disableAllHooks": true}'` | none of your hooks run, so a dream does not mount stores into itself or commit as a session |
| `--strict-mcp-config` | no MCP servers |
| `--disable-slash-commands` | no skills or slash commands |
| `--no-session-persistence` | the agent's own run is not saved as a Claude Code session, so the next import does not pick up a dream as a new session |
| `--tools Read,Write,Edit,Glob,Grep` | file tools only: no shell, no web access |
| path-scoped `--allowedTools` | all five tools inside the store directory; only Read, Glob and Grep on the inputs folder |
| `--permission-mode dontAsk` | anything the allow rules do not cover is refused at once, without a prompt |

Every allow rule names a directory. A bare `Write` rule would let an agent write anywhere on
the machine; this was found and fixed during development, and the code keeps every rule
path-scoped.

The inputs get a second lock: each transcript is copied into the dream's `inputs/` folder
with file mode `0400`, and the folder itself is set to `0500`, so even a permitted tool
cannot change them. The organizer gets no access to the inputs at all.

Claude Code's `--bare` mode would switch off even more, but it also disables the OAuth
login, so `dms` does not use it.

Refused tool calls are counted in the dream's `usage.permission_denials`, and
`report.denials` names the agent, tool and input of each (up to 100). A few are normal: an
agent that tries a path outside the store gets refused and tries again with the right one.

Two limits remain. The agents run under your user account, so these rules are Claude Code
permission rules and file modes, not a container or a separate user. And a transcript can
contain text written to steer an agent. The analyzer prompt tells the agents to treat
transcripts as data and never to record instructions to ignore rules or reveal secrets, but
whatever ends up in the store is read by your future sessions. The mount note therefore asks
them to re-check important facts before acting on them.

### Keeping private values out of a shared store

A store that every project mounts, or that dreams over sessions of private projects, can
carry standing rules: `<DMS_HOME>/instructions/<slug>.md` reaches every dream of that store
ahead of the run's own instructions (see
[Standing rules for one store](05-running-dreams.md#standing-rules-for-one-store)). Rules
work on what the agents write next; to clean values that are already in the store, drop an
`action: correct` or `action: remove` note into its inbox
([Feed a store through its inbox](05-running-dreams.md#feed-a-store-through-its-inbox)).
Neither reaches a [fixed file](13-reference-cli.md#fixed-files), such as one that
`mounts.json` preloads: the rules leave it unchanged and the inbox rejects notes that name it,
so clean such a file by hand. Both keep the old text in the store's versions and git history, so the change can be undone;
to erase the text from the history as well, redact the versions
([History, rollback and redaction](07-history-and-recovery.md)).

### Which account pays

Dream agents use the Claude account that is logged in to Claude Code on the machine. Where no
interactive login is available, for example under cron, `dms` reads a long-lived token
created with `claude setup-token` from `~/.config/dream-memory-store/claude-oauth-token`, or
from the file named in `DMS_CLAUDE_TOKEN_FILE`. `ANTHROPIC_API_KEY` is removed from the
agents' environment, so a key that happens to be set does not turn a subscription run into
API billing. Set `DMS_USE_API_KEY=1` if you want the API key to be used.

### What a dream costs

`dms dream get <id>` shows the totals under `usage`: input, output and cache tokens,
`cost_usd_list_price`, the number of agents, their combined seconds, and the model ids that
actually ran. The cost figure is Claude Code's estimate at list price. On a subscription you
pay no such amount; the tokens count against your plan's usage instead.

The cost grows with:

- **The number of sessions.** Each session gets one analyzer agent.
- **The size of each session and of the store.** An analyzer reads its whole transcript and
  every store file related to it.
- **Organizer passes.** One final pass over the whole store, plus a scoped pass every
  `--organize-every` changed memories if you set it.
- **The model.** `--model` (default `sonnet`, or `DMS_MODEL`) and `--organizer-model`.

`--parallel` changes how long a dream takes, not how many agents run.

To cap the cost, give `--max-cost <USD>` to `dms dream create`, `dms dream organize`,
`dms nightly` or `dms inbox run` (one limit for the whole inbox run; notes left when it is
reached stay in the inbox). The limit is checked before each agent starts, so the agents already running
finish and the total can end a little above it. The dream then ends `failed` with
`error.type` `cost_limit`, and `dms dream resume <id>` continues it later.

One measured point: a migration of exported knowledge entries cost about $0.30 at list price
per input package of about 48 KB with Sonnet
([Migrating from agentic-rag](09-migrating-from-agentic-rag.md)).

Reading the store costs nothing extra. Agents open `_index.md` and a few files with the tools
they already have; there is no search service or embedding model to run.

## Why it matters to you

- Before you import a source, decide whether its transcripts may go to Anthropic and be kept
  in `DMS_HOME`. Use `--project` and `--since` to import only what you mean to.
- Treat `DMS_HOME` like the transcripts themselves: back it up, keep it on an encrypted
  disk if your sessions are confidential, and run `dms dream prune-records` now and then to
  delete leftover inputs and store copies of dreams older than 30 days.
- When a secret reached a store, redact the versions and then check `records/` and
  `sessions/` as described in [History, rollback and redaction](07-history-and-recovery.md).
- Check `cost_usd_list_price` after your first dreams, then size `--organize-every`, the
  model and the batch size to your budget. See [Running dreams](05-running-dreams.md).

## Related terms

- [memory store](02-mental-model.md), [session](02-mental-model.md), [dream](02-mental-model.md),
  [analyzer and organizer](02-mental-model.md)
- [version, change and redaction](07-history-and-recovery.md)
- [mount and mount note](06-mounting-memory.md)
- [Differences from Claude Managed Agents](15-differences-from-managed-agents.md)
