---
id: C-130
title: CLI reference
type: reference
doc_id: dms-docs
readers: [R1, R2]
status: drafted
version: 0.1.0
depends_on: []
assets: []
last_reviewed: unreviewed
summary: Every dms command, subcommand, argument, option, default and choice, with output, exit codes and the mount specification.
---

# CLI reference

## Overview

`dms` is the command line of Dream-Memory-Store. `pip install -e .` installs it as a console
script; without installing, `python3 -m dream_memory_store` from the repository root does the
same. Every command prints JSON on standard output unless the table says otherwise. Progress
lines of a running dream go to standard error.

```text
dms [--home HOME] {store,git,memory,version,session,dream,mount-note,hook,routes,install,doctor,search,eval,nightly} ...
```

A store argument (`<store>`) accepts the store's id (`memstore_…`), its slug or its name. A
reference that matches more than one store fails with `ambiguous store reference`. A session
argument accepts the `sesn_…` id or the id the source tool gave the session.

## Global option

| Option | Default | Meaning |
|---|---|---|
| `--home HOME` | `$DMS_HOME`, else `~/.local/share/dream-memory-store` | Data directory. Put it before the command: `dms --home /path store list`. The directory is created on first use. A relative path or one through a symlink is resolved to the absolute, real path. |

## store

Memory stores.

| Command | Arguments and options | Default | What it does and prints |
|---|---|---|---|
| `dms store create <name>` | `--description TEXT` | `""` | Creates a store, its directory under `memory/<slug>/` and its git repository. The slug is the name lowercased, each run of other characters made one hyphen; a taken slug gets `-2`, `-3` … Prints the store. |
| `dms store list` | `--all` | off | Lists stores in creation order. Without `--all`, archived stores are left out. |
| `dms store get <store>` | | | Prints the store, with `mount_path` and `memory_count`. |
| `dms store archive <store>` | | | Sets `archived_at` and protects the directory. One-way: there is no unarchive. Prints the store. |
| `dms store delete <store>` | `--yes` | off | Removes the directory, the git repository and every memory, version and change record of the store. Without `--yes` it stops with `deleting a store removes its memories and versions; add --yes`. Prints `{"deleted": "<store>"}`. |
| `dms store sync <store>` | `--actor ACTOR` | `manual` | Records what was written directly in the directory as versions and one commit. Prints `{"created", "modified", "renamed", "deleted"}` path lists. |
| `dms store protect <store>` | `--writable` | off | Sets the directory read-only (files `0444`, directories `0555`). `--writable` lifts the protection (`0644`, `0755`). Prints `{"store", "protected"}`. |
| `dms store export <store> <dir>` | | | Copies the store's files into `<dir>`. No records, no git. Prints `{"exported_to": "<dir>"}`. |
| `dms store import <store> <dir>` | | | Copies every file under `<dir>` into the store, overwriting files at the same path, then syncs with actor `import`. Prints the sync result. Refused for an archived store. |
| `dms store clone <store> <name>` | | | Creates a new store with a copy of the files and the full git history. The new store's metadata carries `cloned_from`. The copy is recorded with actor `clone`. Prints the new store. |
| `dms store log <store>` | `--limit N` | `20` | The newest commits of the store's git history: `commit`, `actor`, `date`, `subject`, `refs`, `stat`. |
| `dms store audit <store>` | | | Checks the store's Markdown files without a model call: lines that look like a credential (`secrets`: path, line and kind, never the value), `[[links]]` that match no file by relative path or file name (`dead_links`, code ignored), distinct e-mail addresses and phone numbers (`contacts`), and preloaded files from `mounts.json` that are missing (`protected_missing`). Prints `{"store", "slug", "files", "secrets_count", "secrets", "dead_links_count", "dead_links", "contacts", "protected_missing"}`; lists stop at 100 entries, the counts do not. |
| `dms store git-rebuild <store>` | | | Recreates the git history from the recorded versions. Prints `{"store", "commits", "head"}`. |
| `dms store remote <store> [URL]` | `--unset` | | With `URL`: stores it in the store's metadata as `remote` and sets it as the git remote `origin`. With `--unset`: removes both. With neither: shows the current one. Prints `{"store", "slug", "remote"}`. |
| `dms store push <store>` | `--force` | off | Pushes `main` and all tags to the remote. Refused without a remote, without a commit, or while the directory holds uncommitted changes (`run dms store sync <store> first`). `--force` overwrites the remote's history, needed after a redaction or rebuild. Prints `{"store", "remote", "head", "forced"}`. |
| `dms store pull <store>` | | | Fetches `main` and the tags from the remote and fast-forwards the store to it, lifting and restoring protection, then records the changes as versions with actor `pull:<URL without credentials>` and no extra commit. Refused without a remote, when the directory holds changes not in the history, when the remote has no `main`, and when the histories have diverged. Prints `{"store", "remote", "before", "after", "fast_forward", "synced"}`. |

## git

| Command | Arguments | What it does |
|---|---|---|
| `dms git <store> [args ...]` | Everything after the store is passed to git; a leading `--` is dropped. | Runs git on the store's repository with the store's directory as work tree, for example `dms git team-wiki log -p`. Prints git's output as is and exits with git's exit code. Hooks, global and system git configuration are ignored. |

## memory

Memories in a store. Writes from these commands are recorded with actor `cli`.

| Command | Arguments and options | Default | What it does and prints |
|---|---|---|---|
| `dms memory list <store>` | `--prefix PREFIX` | `/` | Memories whose path starts with the prefix. The prefix must end with `/` and matches whole path segments: `/notes/` finds `/notes/todo.md`, not `/notes-archive/todo.md`. |
| | `--depth N` | `0` | `0` lists the whole subtree, `1` only the immediate children; subdirectories then appear as `{"type": "directory", "path": …}`. Other values fail. |
| `dms memory get <store>` | `--id ID` or `--path PATH` | | Prints the memory with its `content`. `--id` wins when both are given. |
| `dms memory create <store> <path>` | `--content TEXT`, `--file FILE` | empty content | Creates a memory. Fails with `conflict` if a memory already exists at the path. `--file` wins over `--content`. |
| `dms memory update <store> <id>` | `--content TEXT`, `--file FILE` | content unchanged | New content. `--file` wins over `--content`. |
| | `--path NEW_PATH` | path unchanged | Moves the memory; the operation is recorded as `renamed`. |
| | `--precondition SHA256` | none | The `content_sha256` the memory must still have; on mismatch the update fails with `precondition_failed`. |
| `dms memory delete <store> <id>` | | | Deletes the memory. Its versions stay. Prints `{"deleted": "<id>"}`. |

A memory path is absolute inside the store and uses `/`. Empty segments, `.` and `..` are
refused; a missing leading `/` is added.

## version

Memory versions.

| Command | Arguments and options | Default | What it does and prints |
|---|---|---|---|
| `dms version list <store>` | `--memory ID` | all memories | Versions newest first, without content: `id`, `memory_id`, `path`, `operation`, `content_sha256`, `size`, `actor`, `created_at`, `redacted_at`. |
| | `--limit N` | `50` | Maximum number of versions. |
| `dms version get <store> <version>` | | | One version with its `content`. |
| `dms version redact <store> <version>` | | | Sets `content` to null and `redacted_at`, keeps every other field, and rebuilds the git history so the text leaves git as well. The newest version of a live memory cannot be redacted: update or delete the memory first. |
| `dms version prune <store>` | `--days N` | `30` | Deletes versions older than N days, keeping the 3 newest versions of every memory. Prints `{"pruned": <count>}`. The git history is not changed; `dms store git-rebuild` afterwards rebuilds it from the remaining versions. |

`operation` is one of `created`, `modified`, `renamed`, `deleted`.

## session

Session transcripts.

| Command | Arguments and options | Default | What it does and prints |
|---|---|---|---|
| `dms session import <source> [refs ...]` | `source`: one of the sources below | | Imports sessions of one source. Without `refs`, the source's discovery finds the files; sources without discovery need `refs`. A session imported before is updated in place when its text changed. Prints `{"counts": {"created", "updated", "unchanged", "skipped", "failed"}, "sessions": [ids created or updated], "errors": [at most 20]}`. |
| | `--since WHEN` | none | Only files changed since `WHEN`. Applies to discovery only, not to explicit `refs`. |
| | `--project TEXT` | none | Only sessions whose project path contains `TEXT` (a `*` in it is ignored); others count as `skipped`. |
| `dms session list` | `--source NAME` | all | Sessions of one source. |
| | `--project PATTERN` | all | Matches any part of the project path; `*` stands for any text in between. |
| | `--since WHEN` | none | Only sessions imported since `WHEN` (the import time, not the session's own date). |
| | `--limit N` | no limit | Maximum number of sessions. |
| | `--ids` | off | Print one id per line instead of JSON. |
| `dms session show <session>` | | | Prints the rendered transcript as plain text. |
| `dms session sources` | | | Prints each source name with its description. |

Sessions are ordered by `created_at`, then title, then id. The JSON list carries `id`,
`source`, `title`, `project`, `created_at`, `size`.

### Sources

| Source | Discovery (no `refs`) | `refs` |
|---|---|---|
| `claude-code` | `~/.claude/projects/*/*.jsonl` | session `.jsonl` files |
| `codex` | `~/.codex/sessions/**/rollout-*.jsonl` | rollout `.jsonl` files |
| `agy` | `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript_full.jsonl` | `transcript_full.jsonl` files |
| `chatgpt` | none | `conversations.json` or the export `.zip` |
| `claude-ai` | none | `conversations.json` or the export `.zip` |
| `text` | none | `.md`, `.txt`, `.log` or `.markdown` files, or a directory searched recursively; one file is one session |
| `agentic-rag-spool` | none | the uploader's `spool.sqlite` |
| `agentic-rag-docs` | none | `<documents>.jsonl`, optionally `?domain=<d>&chunk_kb=<n>` (default `chunk_kb` 48) |

### Time values

`--since` takes a duration back from now (`30m`, `24h`, `7d`: minutes, hours, days) or an ISO
8601 time. A time without a zone is read as UTC.

## dream

Dreams.

| Command | Arguments and options | Default | What it does and prints |
|---|---|---|---|
| `dms dream create` | `--store STORE` | required | The input store. Must not be archived. |
| | `--sessions IDS` | none | Comma-separated session ids. |
| | `--sessions-file FILE` | none | File with session ids separated by whitespace, usually one per line. Combined with `--sessions`; together at least 1 id. More than 100 ids create a chain of dreams (see below). |
| | `--model MODEL` | `$DMS_MODEL`, else `sonnet` | Model alias or id for all dreaming agents. `sonnet` resolves to the newest Sonnet at run time. |
| | `--organizer-model MODEL` | same as `--model` | Model for the organizer only. |
| | `--instructions TEXT` | `""` | Preferences passed to the analyzers and the organizer. |
| | `--in-place` | off | Update the input store directly. Before the first analyzer, direct edits are synced with actor `external` and HEAD is tagged `pre-dream/<dream>`; without git or without a first commit the files are copied to `records/<dream>/store-before/` instead. Without `--in-place` the dream writes a new store. |
| | `--output-name NAME` | `<input name> dream <YYYY-MM-DD> <last 6 characters of the dream id>` | Name of the new output store. Ignored with `--in-place`. |
| | `--group-size N` | `20` | Analyzers per group; a group finishes before the next starts. |
| | `--parallel N` | `$DMS_PARALLEL`, else `4` | Analyzers running at the same time within a group. |
| | `--organize-every N` | `0` | Run a scoped organizer pass once N memories have changed since the last pass; `0` organizes only at the end. |
| | `--timeout SECONDS` | `1800` | Time limit per analyzer. The organizer gets twice as long. |
| | `--no-limit-wait` | off | On a Claude usage limit, fail the agent at once instead of waiting for the reset and retrying. |
| | `--wait` | off | Run the dream now and print the finished dream. For a chain: run its dreams one after another, stop at the first that does not complete. |
| | `--detach` | off | Start the dream in a background process in its own session (`start_new_session`), so it keeps running when the shell or terminal that started it ends; the printed dream gains a `log` path, `records/<dream>.log`. For a chain: one background process runs `dms dream run-chain` over all its dreams and logs to `records/<first dream>.log`. |
| | `--keep-inputs` | off | Keep the read-only copies of the transcripts in `records/<dream>/inputs/` after the dream ends. Without it they are deleted at the end, whatever the status. |
| | `--protect PATH` | none | A memory path no agent may change, for example `/_pinned.md`; repeatable. The paths that `mounts.json` preloads from the input store (`store:access:/path`) are fixed without it. See [Fixed files](#fixed-files). |
| | `--max-cost USD` | none | Cost limit in US dollars at list price (`usage.cost_usd_list_price`). Checked before each analyzer and before the organizer: once reached, no new agent starts, agents already running finish, and the dream ends `failed` with `error.type` `cost_limit`; `dms dream resume` continues it. A chain shares one limit. |
| `dms dream organize` | `--store STORE` (required), `--model`, `--instructions`, `--protect`, `--max-cost`, `--detach` | `--model`: `$DMS_MODEL`, else `sonnet` | Creates and runs an organize-only dream: no sessions, in place, only the final organizer pass. Exit code 1 unless it completes. The organizer fixes frontmatter, links and `_index.md` and merges the duplicates it notices in that one pass; on a large store that is no thorough de-duplication. |
| `dms dream run <dream>` | | | Runs a `pending` dream in the foreground and prints the finished dream. |
| `dms dream run-chain <dream> [<dream> ...]` | `--max-cost USD` | none | One cost limit for all dreams the call runs: each gets what is left of it (or its own limit, if lower). Runs the given dreams one after another in the foreground: `pending` ones run, `completed` ones are skipped, and the first that ends otherwise (or is already `failed` or `canceled`) stops the chain; the dreams after it stay `pending`. Prints `{"dreams": [...]}` with every given dream, plus `next` after a stop (see below). Exit code 0 only if all completed, otherwise 1. |
| `dms dream resume <dream>` | | | For a `failed` or `canceled` dream: creates a new dream over its sessions that no dream has analyzed into its output store yet, with the same model, instructions and options, in place into that output store, and `options.resumed_from` set to `<dream>`. With no session left it creates an organize-only dream. Prints the new dream. Any other status is refused (`ValueError`, exit 2). |
| | `--max-cost USD` | the dream's own | Cost limit of the new dream. Without it the new dream keeps the limit of the one it continues. |
| | `--wait` | off | Run the new dream now; exit code as `dms dream run`. |
| | `--detach` | off | Run it in a background process in its own session; the printed dream gains a `log` path. |
| `dms dream get <dream>` | | | Prints the dream. |
| `dms dream list` | `--all` | off | Dreams newest first. Without `--all`, archived dreams are left out. |
| | `--limit N` | `20` | Maximum number of dreams; values above 100 count as 100. |
| `dms dream cancel <dream>` | | | Moves a `pending` or `running` dream to `canceled` and stops its process. Canceling a canceled dream changes nothing; a `completed` or `failed` dream cannot be canceled. |
| `dms dream archive <dream>` | | | Sets `archived_at` on a `completed`, `failed` or `canceled` dream. The output store is not touched. |
| `dms dream prune-records` | `--older-than-days N` | `30` | Deletes `records/<dream>/store-before/` and `records/<dream>/inputs/` of every `completed`, `failed` or `canceled` dream that ended more than N days ago (archived dreams included). Logs, `report.json`, `pending` and `running` dreams are left alone. Prints `{"dry_run", "older_than_days", "removed": [{"dream", "path", "bytes"}], "bytes"}`; `bytes` is the total freed. |
| | `--dry-run` | off | Only list what would be removed. |

### Fixed files

A dream keeps some files exactly as they are: every path given with `--protect` and every
path that a route in `DMS_HOME/mounts.json` preloads from the input store. The store's
standing rules do not clean them, and `dms inbox run` rejects removal and correction notes
that name them. Only files that
exist when the dream starts count. Each agent gets a deny rule (`Edit(//<path>)`) for them and
a line in its task naming them. If a file still changes, is stubbed or disappears, the dream
writes the starting content back before it records the agents' changes, so the change never
becomes a version, and lists it in `report.protected.restored` as
`{"path", "stage", "was": "changed" | "deleted"}`.

After the agents, `report.audit` holds the result of `dms store audit` for the dream's output
store. Each secret and dead link carries `new: true` when the store did not have it before the
dream; `new_secrets` and `new_dead_links` count them.

`--wait` and `--detach` exclude each other. With neither, `dms dream create` and
`dms dream resume` only record the dream as `pending`; start it with `dms dream run <dream>`.

### Chains of dreams

`dms dream create` with more than 100 session ids splits them, in the order given, into
batches of at most 100 and creates one dream per batch. The first is an ordinary dream with
the given options. Every later one dreams in place into the store the first writes: with
`--in-place` the input store, otherwise the first dream's new output store
(`options.chain_into` holds the first dream's id; the store is looked up when the dream
starts, and the dream's `inputs` are then set to it). All other options are the same for
every dream. The output is `{"dreams": [...]}` instead of a single dream:

| Mode | Output and exit code |
|---|---|
| `--wait` | `{"dreams": [...]}` in their final states. Exit code 0 if all completed; otherwise 1, the remaining dreams stay `pending`, and `next` lists `dms dream resume <failed> --wait` and, if any are left, `dms dream run-chain <remaining ids>`. |
| `--detach` | `{"dreams": [...], "log": "records/<first dream>.log"}`; exit code 0. |
| neither | `{"dreams": [...], "run": "dms dream run-chain <ids>"}`, all `pending`; exit code 0. |

A dream's `status` moves `pending` → `running` → `completed`, `failed` or `canceled`.
`--wait`, `dms dream run` and `dms dream organize` exit with code 0 only for `completed`,
otherwise with 1; the output's `status` and `error` say why.

| `error.type` | When |
|---|---|
| `inputs_not_processed` | At least one analyzer failed or timed out; `report.failures` names the inputs. |
| `organizer_failed` | The final organizer pass did not finish. |
| `cost_limit` | `--max-cost` was reached; `message` names the amounts. Resume to continue. |
| `internal_error` | Any other exception during the run; `message` names it. |

## mount-note

| Command | Options | What it does |
|---|---|---|
| `dms mount-note` | `--store SPEC`, repeatable, at most 8; or `--cwd DIR` | Prints the plain-text note that tells an agent where its stores are, with access and instructions. Without `--store`, the stores of the [route](#routes) for `--cwd` (default: the current directory). |

## hook

| Command | Arguments and options | What it does |
|---|---|---|
| `dms hook <kind>` | `kind`: `session-start`, `commit`, `claude-session-start`, `claude-permissions` or `claude-commit`; `--client claude\|codex\|agy` (default `claude`); `--store SPEC`, repeatable | See below. Without `--store`, the stores come from the [route](#routes) for the working directory in the hook event (`cwd`, or the first of `workspacePaths`). |

| Kind | Use as | Prints |
|---|---|---|
| `claude-session-start` | Claude Code `SessionStart` hook | `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "<mount note>"}}` |
| `claude-permissions` | One-time settings snippet for `settings.json` | `{"permissions": {"additionalDirectories": [...], "allow": ["Read(/<path>/**)", ...], "deny": [...]}}`; `deny` holds one `Edit` rule per `read_only` store; Claude Code applies it to every file-editing tool. Reads no routes: it covers only the stores given with `--store`, and without `--store` prints empty lists. |
| `claude-commit` | Claude Code `Stop` or `SessionEnd` hook | Reads the hook event from standard input, syncs every `read_write` store with actor `session:<session_id>`, prints `{"suppressOutput": true}`. `read_only` stores are left alone. |
| `session-start` | `SessionStart` hook of the `--client` | Claude Code and Codex: as `claude-session-start`. Antigravity: `{"injectSteps": [{"ephemeralMessage": "<mount note>"}]}`. No stores: `{}`. |
| `commit` | `Stop` hook of the `--client` | As `claude-commit`; the session id is `session_id` or Antigravity's `conversationId`. Prints `{"suppressOutput": true}` for Claude Code and `{}` for the others. |

`session-start` and `commit` never fail the hook: on an error they print the message to
standard error, `session-start` puts a one-line warning into the session instead of the
note, and both exit 0.

### Mount specification

`--store` of `mount-note` and `hook` takes `store[:access[:preload-path]]`:

| Part | Values | Default |
|---|---|---|
| `store` | id, slug or name | required |
| `access` | `read_only` or `read_write` | `read_only` (also when empty, as in `team-wiki::/_pinned.md`); any other value is an error |
| `preload-path` | a file in the store, for example `/_pinned.md` | none |

The text of the preload file becomes the mount's instructions. Instructions longer than 4,096
characters are cut and end with `[... cut at 4,096 characters ...]`.

## routes

`dms routes [--cwd DIR]` prints `{"routes_file", "cwd", "stores"}`: the mount specifications
that `DMS_HOME/mounts.json` gives a session in `DIR` (default: the current directory).

`mounts.json` holds `default` (a list of mount specifications) and `routes` (a list of
`{"project", "stores"}`). `project` matches a working directory that contains it as whole
path segments; the longest matching `project` wins; no match gives `default`. A missing file
means no routes and an empty default. Each list holds at most 8 specifications.

## install

Writes the hooks for mounted stores into the configuration of Claude Code (`--claude`, with permission rules), Codex (`--codex`, `~/.codex/hooks.json`) or Antigravity (`--agy`, entry `dream-memory-store` in `~/.gemini/config/hooks.json`). Exactly one of the three is required. With `--routes` the stores come from `mounts.json`, and the hooks carry no `--store` and pick the stores per session; the Claude Code permission rules then cover every store the routes name. `--scope project` writes `<dir>/.codex/hooks.json` for Codex and is not available for Antigravity.

| Option | Default | Meaning |
|---|---|---|
| `--claude` | one of the three is required | Claude Code: hooks and permission rules in `settings.json`. |
| `--codex` | | Codex: hooks in `hooks.json`, no permission rules. |
| `--agy` | | Antigravity: the entry `dream-memory-store` in `~/.gemini/config/hooks.json`. |
| `--store SPEC` | required unless `--uninstall` or `--routes`; repeatable | A [mount specification](#mount-specification). Every run lists all stores: it replaces what an earlier run wrote. |
| `--routes` | off | Take the stores from [`mounts.json`](#routes) at session start. Not together with `--store`. |
| `--scope user\|project` | `user` | `user` writes `~/.claude/settings.json` (Claude Code) or `~/.codex/hooks.json` (Codex); `project` writes `<dir>/.claude/settings.json` or `<dir>/.codex/hooks.json`. Antigravity has only the user file; `--agy --scope project` fails, use `--settings` for another file. |
| `--project-dir DIR` | current directory | The project directory for `--scope project`. |
| `--settings FILE` | none | Write this file instead; overrides `--scope`. |
| `--dry-run` | off | Print the result, change nothing. |
| `--uninstall` | off | Remove only the entries `dms install` wrote. Takes no `--store` and no `--routes`. |

What it writes for Claude Code and Codex:

| Key | Entry |
|---|---|
| `hooks.SessionStart` | `{"hooks": [{"type": "command", "command": "<command>"}]}`, the command as in the table below. |
| `hooks.Stop` | The same with the commit command and only the `read_write` stores; left out when there is none. |
| `permissions.additionalDirectories`, `permissions.allow`, `permissions.deny` | Claude Code only: the entries of `dms hook claude-permissions` for the same stores, appended to the existing lists. Empty lists are not created. With `--routes`, the stores are every store `mounts.json` names, `read_write` if any entry writes to it. |

For Antigravity it sets one top-level key and leaves the rest of the file alone:

```json
{"dream-memory-store": {"enabled": true,
  "SessionStart": [{"type": "command", "command": "<command>", "timeout": 30}],
  "Stop": [{"type": "command", "command": "<command>", "timeout": 30}]}}
```

`Stop` is left out when no store is `read_write`.

| Target | SessionStart command | Stop command |
|---|---|---|
| `--claude` with `--store` | `<dms> hook claude-session-start --store …` with every `--store` | `<dms> hook claude-commit --store …` with the `read_write` stores |
| `--claude --routes` | `<dms> hook session-start --client claude` | `<dms> hook commit --client claude` |
| `--codex`, `--agy` with `--store` | `<dms> hook session-start --client codex` (or `agy`) `--store …` | `<dms> hook commit --client codex` (or `agy`) `--store …` with the `read_write` stores |
| `--codex --routes`, `--agy --routes` | `<dms> hook session-start --client codex` (or `agy`) | `<dms> hook commit --client codex` (or `agy`) |

With `--routes` the commands carry no `--store`; the hook picks the stores from
`mounts.json` when the session starts. The `Stop` hook is written when some entry in the file
mounts a store `read_write`.

`<dms>` is the absolute path of the running `dms` script, or the absolute path of the Python
interpreter followed by `-m dream_memory_store` when `dms` was started as a module. When the
data directory is not `~/.local/share/dream-memory-store`, `--home <absolute path>` follows.
Arguments are quoted for the shell.

`dms install` recognises its own entries by content: hook handlers whose command contains
`dms` or `dream_memory_store` and `hook session-start` or `hook commit`, with or without the
`claude-` prefix, and permission entries that point into `<DMS_HOME>/memory/`. Before it
adds new entries it removes these; a hook entry or list left empty by that removal is removed
too. In the Antigravity file its entry is the key `dream-memory-store`, replaced as a whole.
Every other key, hook and rule stays. When the result differs from the file, the file is first copied to
`<file>.dms-backup-<YYYYMMDDTHHMMSSffffffZ>` (UTC) and then replaced. An unchanged result
writes nothing.

Prints `{"target", "settings", "action", "changed", "dry_run", "backup"}`; an install adds
`hooks` (the commands) and, for Claude Code, `permissions` (the rules). A Codex install that
changes the file, or would change it with `--dry-run`, adds `next`: trust the new hooks,
because untrusted hooks do not run. With `--trust` (Codex only, not with `--uninstall`) the
install then asks `codex app-server` (`hooks/list`) for the hooks dms wrote and records the
current hash of each untrusted or modified one as trusted (`config/batchWrite`), as the Codex
app does when you approve a hook; other hooks are left alone. The result gains
`trust: {"trusted": [keys], "hooks": [{"key", "eventName", "command", "trustStatus",
"currentHash"}]}`, or `trust: {"error"}` when Codex could not be asked, and `next` is dropped
once every dms hook is trusted. `DMS_CODEX_BIN` overrides the `codex` found on `PATH`. A dry
run skips the trust step and adds `would_write` (the whole resulting file).
`warnings` lists `read_write` stores whose directory is protected and, for Codex and
Antigravity, which have no deny rules, `read_only` stores whose directory is still writable;
each warning names the `dms store protect` command that fixes it. An unknown store fails with
`not_found`; a settings or hooks file whose `hooks` or `permissions` are not JSON objects, or
whose hook event is not an array, fails with `ValueError` (exit 2).

## doctor

| Command | Options | What it does |
|---|---|---|
| `dms doctor` | `--json` | Runs the checks below and prints one line per check: `ok`, `warn` or `fail`, the check's name and a detail, then `fix: …` for `warn` and `fail`. With `--json`: `{"ok", "checks": [{"name", "status", "detail", "fix"}]}`. Exit code 1 if any check fails, else 0. |

| Check | `ok` | `warn` | `fail` |
|---|---|---|---|
| `claude` | The CLI was found; shows its path and `claude --version`. | | Not found (`DMS_CLAUDE_BIN`, then `PATH`), or `--version` failed. |
| `login` | `claude auth status` reports `loggedIn`, or `CLAUDE_CODE_OAUTH_TOKEN` is set, or the token file exists. | | None of these. |
| `token file` | Only when the token file (`DMS_CLAUDE_TOKEN_FILE`, else `~/.config/dream-memory-store/claude-oauth-token`) exists: mode `600`. | Readable or writable for group or others. | |
| `token age` | Only when the token file exists: younger than 335 days by its modification time. | 335 days or older: a token from `claude setup-token` lasts a year. | 365 days or older: the token has probably expired. |
| `api key` | `ANTHROPIC_API_KEY` not set, or set and used because `DMS_USE_API_KEY=1`. | Set but ignored by dreams. | |
| `git` | git found; shows `git --version`. | git missing. | |
| `home` | `DMS_HOME` is writable. | | Not writable. |
| `home space`, `temp space` | Free space of `DMS_HOME` and of the temporary directory. | Less than 1 GB free. | |
| `store <slug>: git` | Repository present and `git status --porcelain` empty; shows HEAD. | No repository, git error, or uncommitted paths in the mount. | |
| `store <slug>: memories` | Up to 9,000 memories. | More than 9,000. | 10,000 or more. |
| `store <slug>: index` | `_index.md` up to 20 KB, or none yet. | Larger than 20 KB. | |
| `store <slug>: audit` | No possible secret, no dead link, no missing preloaded file; shows the contact counts and the number of open `CONFLICT` lines. | Any of these; shows the count and the first finding, fix: `dms store audit <slug>`. | |
| `codex hooks` | Only when Codex's `hooks.json` (`$CODEX_HOME`, else `~/.codex`) holds dms hooks: `codex app-server` reports all of them trusted. | One or more `untrusted` or `modified` (Codex skips them without a message), fix: `dms install --codex --trust`; or Codex could not be asked. | |
| `routes` | Only when `DMS_HOME/mounts.json` exists: it parses and every store it names exists; shows the number of routes and of default stores. | | The file does not parse, has the wrong shape, or names an unknown store; until it is fixed, hooks that read it mount nothing and say why. |
| `dream <id>` | A dream recorded as `running` whose process is alive. | | A `running` dream without a live process; fix: `dms dream cancel <id> && dms dream resume <id> --wait`. `dms nightly` does this itself for its store. |

Archived stores are checked too. The calls to `claude` run with the agents' environment, so
the login check sees what a dream sees.

## conflicts

| Command | Options | What it does |
|---|---|---|
| `dms conflicts <store>` | `--count` | Lists every line outside code that contains the word `CONFLICT`: where the organizer kept two statements that cannot both be true and could not tell which is current. Prints `{"store", "slug", "count", "conflicts": [{"path", "line", "text"}]}` in path order, `text` cut to 500 characters. With `--count` only the number. Settle a conflict by editing the file: keep the right statement, note what it replaced and when. |

## search

| Command | Arguments and options | Default | What it does |
|---|---|---|---|
| `dms search <store> <query>` | `--limit N` | `10` | Ranks the store's `.md` files for a person: each query word longer than two characters scores one point per occurrence in the file and five if it appears in the file name. Prints `[{"path", "score"}]`, highest first. Agents use their own Grep instead. |

## eval

Scores how well the stores answer a questions file, and keeps a history of the scores.

| Command | Arguments and options | Default | What it does and prints |
|---|---|---|---|
| `dms eval` or `dms eval run` | `--questions FILE` | required | A JSON list of `{"id", "domain", "question", "facts"}`. Every question is answered by one isolated agent per system and run, then graded by a judge agent that counts the `facts` the answer states. Prints `{"summary": {<system>: {...}}, "out", "history"}`. |
| | `--store-map MAP` | none | `domain=store,…`: the store for a domain. Without an entry, the store whose name, slug or id equals the domain. The store named `general` (or mapped as `general`) is mounted next to it if it exists. A domain without a store fails with `not_found` before any agent runs. |
| | `--systems LIST` | `dms` | Comma-separated: `dms` (the stores, Read, Glob and Grep scoped to their directories) and `rag` (an agentic-rag MCP server, read-only). Other names fail with `ValueError`. |
| | `--runs N` | `1` | Answers per question and system. |
| | `--parallel N` | `3` | Answers at the same time. |
| | `--model MODEL` | `$DMS_MODEL`, else `sonnet` | Model of the answering agents and the judge. |
| | `--persona TEXT` | `You are an assistant.` | First sentence of the answer prompt. |
| | `--mcp-python PYTHON` | `python3` | Interpreter that can import `agentic_rag`; only for `rag`. |
| | `--resume FILE` | none | An earlier results file: answers that succeeded and were graded are kept, the others run again. |
| | `--out FILE` | `DMS_HOME/eval/results-<YYYYMMDDTHHMMSSZ>.json` | Results file: `{"summary", "results", "history"}`, `results` with every answer and grade. |
| `dms eval history` | `--store STORE` | all runs | The lines of `DMS_HOME/eval/history.jsonl`, oldest first: `{"timestamp", "questions", "stores": [{"slug", "head", "memory_count"}], "scores": {<system>: mean_score}, "change": {<system>: difference to the previous listed line}, "mean_cost_usd"}`. `head` is shortened to 12 characters. `--store` keeps the runs that included that store; a slug of a deleted store works too. |

Per system the summary holds `answers`, `mean_score` (share of key facts stated, 0 to 1),
`contradictions`, `mean_cost_usd`, `mean_input_tokens`, `mean_seconds`, `mean_turns` and
`not_found` (answers containing `not found` or `nicht gefunden`). Progress lines go to
standard error. `python3 scripts/eval/compare.py [--home HOME] <options>` runs `dms eval`
with the same options from a checkout.

## nightly

Imports new sessions and dreams over them in place.

| Option | Default | Meaning |
|---|---|---|
| `--store STORE` | required | The store to update in place. |
| `--source LIST` | `claude-code,codex,agy` | Comma-separated sources. Each must support discovery, except `text:<glob>`: note files (`.md`, `.txt`, `.log`, `.markdown`) matching the glob (`~` expanded, `**` recursive), each imported as one `text` session. A comma inside `{...}` belongs to the glob. Repeat `text:` for several globs. See [Notes in the nightly run](#notes-in-the-nightly-run). |
| `--exclude-text GLOB` | none | Skip note files whose full path or file name matches, for example `MEMORY.md`. Repeatable. Files under `DMS_HOME` (inbox notes, memory files, session copies) are always skipped. |
| `--project TEXT` | none | Only sessions whose project path contains `TEXT`. Repeat the option or separate values with commas for several projects; a session that matches more than one is dreamed over once. |
| `--exclude-project TEXT` | none | Skip sessions whose project path contains `TEXT`, for example a subfolder where a tool runs `claude -p` on its own. Repeatable and comma-separated like `--project`. |
| `--since WHEN` | last successful run, else 24 hours ago | Start of the window. |
| `--state NAME` | the store's slug | Name of the state file `nightly-<NAME>.json`. Give two runs into the same store different names, for example one for Antigravity sessions without a project filter, so neither moves the other's window. Letters, digits, `.`, `_` and `-` only. |
| `--model MODEL` | `$DMS_MODEL`, else `sonnet` | Model for every agent, organizer included. |
| `--instructions TEXT` | `""` | Dream preferences. |
| `--organize-every N` | `0` | As in `dms dream create`. |
| `--parallel N` | `$DMS_PARALLEL`, else `4` | As in `dms dream create`. |
| `--protect PATH` | none | As in `dms dream create`. |
| `--max-cost USD` | none | One cost limit for the whole night, resumed and new dreams together. A dream that reaches it ends `failed` (`cost_limit`), the rest of the chain is canceled, and the window stays open for the next night. |
| `--no-recover` | off | Leave stale dreams alone. By default the run first cancels every dream recorded as `running` whose process is gone and resumes those that write this store; their sessions are not dreamed over twice. |
| `--eval-questions FILE` | none | After a night with new sessions whose dreams all completed, run `dms eval` with this file, the night's `--model` and otherwise the defaults. Domains that name no store use the nightly store. The result is added to the output as `eval`; an error there is reported as `{"error"}` and does not change the exit code. |

Group size (20) and agent timeout (1800 seconds) keep their defaults. New and changed
sessions are dreamed over in place as a chain of dreams of at most 100 sessions each (see
[Chains of dreams](#chains-of-dreams)); a dream that does not complete stops the chain and the
dreams after it are canceled. The start time of a run is saved in
`<DMS_HOME>/nightly-<slug>.json` (or `nightly-<NAME>.json` with `--state`) only when every dream completed, so a failed night keeps its
window for the next run. Prints `{"since", "sessions", "dreams": [{"id", "status", "usage",
"error"}]}` with every dream of the chain (resumed dreams first), plus `recovered`
(`[{"dream", "store", "resumed"}]`) when stale dreams were found, `text`
(`{"files", "changed", "counts"}`) with `text:` sources, and `eval` with
`--eval-questions`.

### Notes in the nightly run

`--project`, `--exclude-project` and the time window do not apply to `text:` files. Instead
the state file keeps `text_files`, the SHA-256 of each matching file as the last completed
night saw it, and a night takes every file that is new or whose content differs. On the
first night (no `text_files` yet) only files modified since the window start are taken, and
the others are recorded as known, so pointing the run at a folder of old notes does not
dream over all of them at once. `text_files` is saved only when every dream of the night
completed: after a failed night the same files are taken again, even though their sessions
exist already. Files that cannot be read are left out of `text_files` and retried. Files under
`DMS_HOME` are never taken, even when a glob covers them: inbox notes are for `dms inbox run`,
and the memory files and session copies there are no notes.

## inbox

Takes in the notes in `<DMS_HOME>/inbox/<store>/`; see
[Feed a store through its inbox](05-running-dreams.md#feed-a-store-through-its-inbox).

| Command | Options | Meaning |
|---|---|---|
| `dms inbox plan [STORE ...]` | `--protect PATH` (repeatable) | Prints `{<store>: {"store", "inbox", "actions_disabled", "store_rules", "inbox_instructions", "notes": [{"note", "action", "status", "targets", "reason", "errors"}]}}`. Status is `to_dream`, `ready` (a removal), `rejected`, `dreamed, to move` or `skipped (actions disabled)`. A removal or correction note that names a [fixed file](#fixed-files) is `rejected`. Imports, dreams and moves nothing. Exit code 1 when a store could not be planned (for example an inbox folder that names no store), else 0. |
| `dms inbox run [STORE ...]` | `--model` (`$DMS_MODEL`, else `sonnet`), `--parallel` (`$DMS_PARALLEL`, else `3`), `--protect PATH` (repeatable), `--max-cost USD` | `--protect`: as in `dms nightly`, and removal or correction notes that name such a path are rejected. `--max-cost`: one cost limit for the whole run, every store, note and resumed dream together; notes left when it is reached stay in the inbox. Per store: first cancels the store's stale dreams and runs what is left of them (a correction dream with nothing left, or any correction dream while inbox actions are disabled, is not resumed), then applies `action: remove` notes, then dreams each `action: correct` note in its own dream (one analyzer, no organizer) and checks that note's `changed` files against its own targets (`out_of_scope`; `status` `not_applied` when none of them changed or one was written back as a fixed file, `applied_unverified` when the note's dream is from an earlier, stopped run, or changed no target after a stopped dream of the note), then dreams the plain notes (group size 20, with organizer), all in place. A note that reuses the name of an earlier, filed note (even an identical copy) gets its own dream and is filed as `<name>-2.md`, …. Progress goes to standard error. Exit code 1 when a dream did not complete, a note was rejected or not applied, the cost limit left notes behind, or a store failed. |

Without a store name both commands take every folder in `<DMS_HOME>/inbox/` whose name does
not start with `_` or `.`. An error of one store (for example an inbox folder that names no
store) is reported on standard error and the other stores still run. The same logic runs as
`python -m dream_memory_store.inbox [--dry-run] [--max-cost USD] [--protect PATH ...]
[STORE ...]`, which skips named stores that have no inbox folder.

## Errors and exit codes

| Exit code | When |
|---|---|
| `0` | Success. `dms dream create` without `--wait` returns 0 once the dream is recorded or started, whatever its later outcome. |
| `1` | `dms dream create --wait`, `dms dream resume --wait`, `dms dream run`, `dms dream run-chain`, `dms dream organize`, `dms nightly` or `dms inbox run`: a dream did not complete; `dms inbox run` also when a note was rejected or not applied, the cost limit left notes behind, or a store failed. `dms inbox plan`: a store could not be planned. `dms store delete` without `--yes`. `dms doctor`: a check failed. |
| `2` | A refused request, printed on standard error as `{"error": {"type": …, "message": …}}`. Invalid command-line arguments also exit with 2, with argparse's usage message instead of JSON. |
| git's code | `dms git`. |

| `error.type` | Meaning |
|---|---|
| `invalid_request` | Invalid path, prefix, depth, name, ambiguous store reference, archived store, redaction of a live head, or a refused or failed `store push` or `store pull`. |
| `not_found` | Store, memory or version not found. |
| `conflict` | A memory already exists at the path. |
| `precondition_failed` | `--precondition` does not match the memory's `content_sha256`. |
| `memory_limit_exceeded` | The write would take the store over 10,000 memories. |
| `KeyError` | Unknown session, dream or source. |
| `ValueError` | Dream rule broken: session count, archived input store, wrong status for run, resume, cancel or archive; a source without discovery and no `refs`; an access other than `read_only` or `read_write`, or more than 8 stores, in `--store`; `dms eval` without `--questions`, with an unknown system, or with a question that lacks a field; `dms install` without stores (`give at least one --store, routes with stores (or --uninstall)`, also when `mounts.json` names none), with `--store` and `--routes`, with `--uninstall` and `--store` or `--routes`, or with `--agy --scope project`; a settings or hooks file of Claude Code, Codex or Antigravity that has the wrong shape; a `mounts.json` with the wrong shape; `dms mount-note` without `--store` in a directory no route matches and without a default. |
| `JSONDecodeError` | A settings, hooks or `mounts.json` file that is not valid JSON. |

## Limits and defaults

| Limit | Value |
|---|---|
| Memories per store | 10,000 |
| Sessions per dream | 1 to 100; `dms dream create` and `dms nightly` chain several dreams for more |
| Stores per mount note or hook | 8 |
| Mount instructions | 4,096 characters |
| `dms dream list --limit` | 100 |

Environment variables (`DMS_HOME`, `DMS_MODEL`, `DMS_PARALLEL` and those of the agent runner)
are listed in [Data layout and Python API reference](14-reference-data-and-python-api.md#environment-variables).
