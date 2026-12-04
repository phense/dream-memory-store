---
id: C-140
title: Data layout and Python API reference
type: reference
doc_id: dms-docs
readers: [R2]
status: drafted
version: 0.1.0
depends_on: [C-110]
assets: []
last_reviewed: unreviewed
summary: The DMS_HOME files, the SQLite schema, id formats, environment variables, transcript limits and the public classes and methods of the Python package.
---

# Data layout and Python API reference

## Overview

Everything Dream-Memory-Store keeps lives in one data directory, `DMS_HOME`. This chapter
lists its files, the SQLite tables, the id formats, the environment variables and the public
Python API of the `dream_memory_store` package. The command line is in
[CLI reference](13-reference-cli.md); how the parts work together is in
[Architecture](11-architecture.md).

## DMS_HOME layout

`DMS_HOME` defaults to `~/.local/share/dream-memory-store`. `dms --home` or the `DMS_HOME`
variable change it. The directories are created on first use.

| Path | Mode | Content |
|---|---|---|
| `dms.sqlite` | | Records of stores, memories, versions, changes, sessions and dreams. WAL mode, so `dms.sqlite-wal` and `dms.sqlite-shm` sit next to it while it is open. |
| `memory/<slug>/` | `0755` / `0644` writable, `0555` / `0444` protected | One directory per store: the mount the agents read and write. |
| `sessions/` | `0700` | One rendered transcript per session. |
| `sessions/<sesn-id>.txt` | `0600` | The transcript in plain-text format. |
| `records/` | `0700` | Per-dream working files. |
| `records/<dream-id>/inputs/<NNN>-<sesn-id>.txt` | `0400`, directory `0500` | Read-only copies of the dream's input transcripts, numbered from `001`. Deleted when the dream ends unless `keep_inputs` is set; a killed dream leaves them, and `prune_records` removes them later. |
| `records/<dream-id>/logs/analyzer-<NNN>-<sesn-id>.json` | `0600` | Each analyzer's command (message replaced by `<message>`), message, exit code, standard output and the last 4,000 characters of standard error. |
| `records/<dream-id>/logs/organizer-<label>.json` | `0600` | The same for each organizer pass; `<label>` is `final` or `scoped<group>`. |
| `records/<dream-id>/store-before/` | | Copy of the store before an in-place dream, made only when git is missing or the store has no commit (and by in-place dreams before `pre-dream/` tags). Not part of the git history. Removed by `prune_records`. |
| `records/<dream-id>/report.json` | | `{"report": …, "usage": …}` at the end of the run. |
| `records/<dream-id>.log` | | Output of a dream started with `--detach`; for a chain, the log of the whole chain under the first dream's id. |
| `git/<slug>.git` | `git/` is `0700` | The store's git repository; its work tree is `memory/<slug>/`. Tags: `dream/<dream-id>` on the result of a completed dream, `pre-dream/<dream-id>` on the state an in-place dream started from, `pre-inbox/<YYYYMMDDTHHMMSS>-<note>` on the state before an inbox removal (the restore point of its `undo_steps`). A shared store has the remote `origin` and, after a pull, `refs/remotes/origin/main`. During a rebuild `<slug>.git.rebuild` and `<slug>.git.old` exist briefly. |
| `locks/<memstore-id>.lock` | | File locked with `flock` while a store is written. |
| `mounts.json` | | Optional. The routes: which stores a session gets, chosen by its working directory. Written by you, read by the hooks, `dms routes`, `dms mount-note`, `dms install --routes` and `dms doctor`. Format: [routes in the CLI reference](13-reference-cli.md#routes). |
| `instructions/<slug>.md` | | Optional standing rules of a store, passed to every dream of it as `<store_rules>`. See [Standing rules for one store](05-running-dreams.md#standing-rules-for-one-store). |
| `instructions/<slug>.inbox.md` | | Optional instruction for the plain notes of that store's inbox, added to the built-in one. |
| `inbox/<slug>/*.md` | | Notes waiting for `dms inbox run`; handled ones move to `done/<YYYY-MM>/` (with `<note>.result.json` for removals and corrections: a removal's `undo_steps` are the commands that restore a file, a correction's `dream` and `session` name its dream and the note's session, and its `changed` and `out_of_scope` cover that dream, its `status` is `applied`, `not_applied` (no target changed, or `restored` names targets written back as fixed files) or `applied_unverified` (the dream is from an earlier, stopped run: no `changed`, check against `restore_point`; or it changed no target but continued stopped dreams of the note, named in `earlier_dreams`); `filed_as` is the note's path under `inbox/<slug>/`, `<note>-2.md`, … when its name was taken), invalid ones to `rejected/`. A reused note name never overwrites an earlier note or result. `inbox/.actions-disabled` switches removals and corrections off. |
| `records/inbox-actions.jsonl` | | One JSON line per applied or rejected removal or correction note: store, note, action, targets, reason, status and the details of the result. |
| `nightly-<state>.json` | | `{"last_run": "<ISO time>", "text_files": {"<path>": "<sha256>"}}`: `last_run` is the start of the last fully completed `dms nightly`; `text_files` (only with `text:<glob>` sources) maps each note file to the SHA-256 of its content at the last completed night, see [Notes in the nightly run](13-reference-cli.md#notes-in-the-nightly-run). `<state>` is the `--state` name, by default the store's slug. |
| `eval/history.jsonl` | | One JSON line per `dms eval` run, see [Eval history](#eval-history). |
| `eval/results-<YYYYMMDDTHHMMSSZ>.json` | | Results of a `dms eval` run without `--out`: `{"summary", "results", "history"}`. |

Outside `DMS_HOME`, the agent runner reads `~/.config/dream-memory-store/claude-oauth-token`
if it exists (see [Environment variables](#environment-variables)). `dms install` writes the
settings or hooks file of one client: `--claude` a Claude Code `settings.json` (by default
`~/.claude/settings.json`), `--codex` a Codex `hooks.json` (by default
`~/.codex/hooks.json`), `--agy` the Antigravity `~/.gemini/config/hooks.json`. Before it
changes an existing file, it copies it to `<file name>.dms-backup-<YYYYMMDDTHHMMSSffffffZ>`
in the same directory, for example `hooks.json.dms-backup-…`. The backups are never removed
by `dms`.

### Files inside a store

| File | Meaning |
|---|---|
| `_index.md` | The table of contents agents read first. The organizer keeps it complete; entries are lines starting with `[[`. |
| `_pinned.md` | Optional small file whose text a mount can preload into its instructions. |
| `*.md` | Memories: small linked Markdown files. |
| `.<name>.dms-tmp` | Temporary file of an API write, renamed into place at once; excluded from git. |

A file whose whole text is `MOVED TO [[<slug>]]` is a stub the organizer leaves after a merge
or rename. The dream deletes stubs after the final organizer pass.

## Identifiers

An id is a prefix, `_01`, and 22 random characters from `A-Z`, `a-z` and `0-9`, for example
`memstore_01` followed by 22 characters.

| Prefix | Identifies | Constant in `ids.py` |
|---|---|---|
| `memstore_` | memory store | `STORE` |
| `mem_` | memory | `MEMORY` |
| `memver_` | version | `VERSION` |
| `memchg_` | change (one commit-sized unit) | `CHANGE` |
| `sesn_` | session | `SESSION` |
| `drm_` | dream | `DREAM` |

Timestamps are ISO 8601 in UTC with seconds precision and a `Z` suffix, for example
`2026-11-30T09:15:00Z`.

## SQLite schema

The connection runs with `journal_mode=wal`, `foreign_keys=on` and `busy_timeout=60000`.
Columns marked JSON hold JSON text; the Python API returns them decoded.

### stores

| Column | Type | Notes |
|---|---|---|
| `id` | text, primary key | `memstore_…` |
| `name` | text, not null | |
| `slug` | text, not null, unique | Directory name under `memory/`; stays when the name changes. |
| `description` | text, default `''` | |
| `metadata` | text, default `'{}'` | JSON; a clone carries `cloned_from`, a shared store `remote` (the URL set with `dms store remote`). |
| `created_at`, `updated_at` | text, not null | |
| `archived_at` | text | Set once by archive. |

### memories

| Column | Type | Notes |
|---|---|---|
| `id` | text, primary key | `mem_…` |
| `store_id` | text, not null | References `stores(id)`, cascade on delete. |
| `path` | text, not null | Absolute path inside the store. |
| `content_sha256` | text, not null | SHA-256 of the UTF-8 content. |
| `size` | integer, not null | Bytes. |
| `created_at`, `updated_at` | text, not null | |
| `deleted_at` | text | Set on delete; the row stays. |

Index `memories_live_path`: unique on `(store_id, path)` where `deleted_at is null`.

### versions

| Column | Type | Notes |
|---|---|---|
| `id` | text, primary key | `memver_…` |
| `store_id` | text, not null | References `stores(id)`, cascade on delete. |
| `memory_id` | text, not null | |
| `path` | text, not null | Path after the operation. |
| `operation` | text, not null | `created`, `modified`, `renamed` or `deleted`. |
| `content` | text | Null for `deleted` and after redaction. |
| `content_sha256` | text | Null for `deleted`. |
| `size` | integer, default 0 | |
| `actor` | text, not null | Who made the change. |
| `created_at` | text, not null | |
| `redacted_at` | text | |
| `change_id` | text | `memchg_…`; added by migration to databases from before git history, null in those old rows. |

Index `versions_by_memory` on `(store_id, memory_id, created_at)`.

### changes

| Column | Type | Notes |
|---|---|---|
| `id` | text, primary key | `memchg_…` |
| `store_id` | text, not null | References `stores(id)`, cascade on delete. |
| `actor` | text, not null | Becomes the git author. |
| `subject` | text, not null | Commit subject. |
| `body` | text, default `''` | Commit body: agents' summaries and the file list. |
| `created_at` | text, not null | |
| `commit_sha` | text | Set once the commit exists. |

Index `changes_by_store` on `(store_id, created_at)`.

### sessions

| Column | Type | Notes |
|---|---|---|
| `id` | text, primary key | `sesn_…` |
| `source` | text, not null | Source name. |
| `external_id` | text, not null | The id the source tool gave the session. Unique together with `source`. |
| `title`, `agent`, `model`, `project`, `origin` | text, default `''` | `origin` is the file or record the transcript came from. |
| `created_at`, `updated_at`, `imported_at` | text, not null | |
| `size` | integer, not null | Bytes of the rendered transcript. |
| `digest` | text, not null | SHA-256 of the rendered transcript; an unchanged digest means an unchanged session. |
| `metadata` | text, default `'{}'` | JSON; `agentic-rag-docs` sessions carry `domain` and `entries`. |

### dreams

| Column | Type | Notes |
|---|---|---|
| `id` | text, primary key | `drm_…` |
| `status` | text, not null | `pending`, `running`, `completed`, `failed`, `canceled`. |
| `inputs` | text, not null | JSON: `[{"type": "memory_store", "memory_store_id"}, {"type": "sessions", "session_ids": [...]}]` |
| `outputs` | text, default `'[]'` | JSON: `[{"type": "memory_store", "memory_store_id"}]` once the run has its output store. |
| `model` | text, not null | |
| `instructions` | text, default `''` | |
| `options` | text, default `'{}'` | JSON of `DreamOptions`. |
| `session_id` | text | Present for parity with the Dreams API; never set. |
| `created_at` | text, not null | |
| `started_at`, `ended_at`, `archived_at` | text | |
| `usage` | text, default `'{}'` | JSON of `Usage`. |
| `report` | text, default `'{}'` | JSON, see [Dream report](#dream-report). |
| `error` | text | JSON `{"type", "message"}` or null. |
| `pid` | integer | Process running the dream; cleared at the end. |

## Eval history

Each `dms eval` run appends one line to `eval/history.jsonl`:

| Field | Meaning |
|---|---|
| `timestamp` | End of the run, UTC, ISO 8601 with `Z`. |
| `questions`, `question_count` | File name of the questions file and its number of questions. |
| `runs`, `model` | As given. |
| `stores` | `[{"slug", "head", "memory_count"}]` of every store the `dms` system read, with its git HEAD at the end of the run. Empty for a `rag`-only run. |
| `summary` | Per system: `answers`, `mean_score`, `contradictions`, `mean_cost_usd`, `mean_input_tokens`, `mean_seconds`, `mean_turns`, `not_found`. |

## Environment variables

| Variable | Read by | Effect |
|---|---|---|
| `DMS_HOME` | `config.default_home` | Data directory. Default `~/.local/share/dream-memory-store`. |
| `DMS_MODEL` | `dms dream create`, `dms dream organize`, `dms nightly`, `dms inbox run`, `dms eval` | Default of `--model`. Default `sonnet`. |
| `DMS_PARALLEL` | `dms dream create`, `dms nightly`, `dms inbox run` | Default of `--parallel`. Default `4`; `3` for `dms inbox run`. |
| `DMS_INBOX_ACTIONS_DISABLED` | `dms inbox run` | `1`, `true`, `yes` or `on` leaves removal and correction notes in the inbox untouched; a stale correction dream is canceled, not resumed. |
| `DMS_CLAUDE_BIN` | runner | Path of the Claude Code CLI. Default: `claude` on `PATH`. |
| `DMS_USE_API_KEY` | runner | `1` keeps `ANTHROPIC_API_KEY` in the agents' environment. Otherwise it is removed so the local Claude login is used. |
| `DMS_CLAUDE_TOKEN_FILE` | runner | File holding a token from `claude setup-token`. Default `~/.config/dream-memory-store/claude-oauth-token`. Read only when the file exists and `CLAUDE_CODE_OAUTH_TOKEN` is not set. |
| `CLAUDE_CODE_OAUTH_TOKEN` | runner | Passed through to the agents when set; otherwise filled from the token file. |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` | runner | Always set to `1` for the agents. |
| `GIT_*` | git calls | Removed before every git call. `GIT_CONFIG_GLOBAL` is set to the null device and `GIT_CONFIG_NOSYSTEM=1`, so personal git settings never apply. Exception: the network calls of `store push` and `store pull` keep your git configuration and the variables starting with `GIT_SSH`, `GIT_ASKPASS`, `GIT_TERMINAL_PROMPT` and `GIT_SSL_`. |

## Transcript format and limits

`transcript.render` writes every session in the plain-text layout of the cookbook's analyzer
prompt: a `SESSION <id>: <title> (…)` line, optional `NOTE ABOUT THIS FILE:` lines, a
`=== primary thread: <agent> ===` or `=== sub-thread <id>: <agent> ===` header per thread, and
blocks labeled `USER:`, `AGENT:`, `TOOL CALL <name>:`, `TOOL RESULT (<name>):` (with
` [error]` on failed results), `THREAD MESSAGE SENT to <name>:`,
`THREAD MESSAGE RECEIVED from <name>:` and `EVENT <type>:`. A text line that starts like a
label is indented by one space, and a note says so.

Long texts are cut to a head (70 %) and a tail (30 %) with
`[... N characters left out ...]` between them:

| `Limits` field | Applies to | Default |
|---|---|---|
| `tool_result_chars` | tool results | 3,000 characters |
| `tool_call_chars` | tool call inputs and `EVENT` lines | 2,000 characters |
| `message_chars` | user, agent and thread messages | 12,000 characters |

Plain notes (`text` source) and `agentic-rag-docs` sessions are kept whole. `scrub` masks
values that look like credentials with `[REDACTED]` in every session: private key blocks,
`sk-…` keys, GitHub tokens (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_`), Slack
tokens (`xox…`), AWS access key ids (`AKIA…`), JSON web tokens, and the value after
`password`, `passwort`, `kennwort`, `passwd`, `secret`, `token`, `api_key` or
`client_secret` (also written with `-` or without a separator, any case, the name optionally
quoted) followed by `:` or `=` and a value of at least six characters.

## Limits

| Limit | Value | Where |
|---|---|---|
| Memories per store | 10,000 | `store.MAX_MEMORIES`; checked on create and on sync. |
| Sessions per dream | 1 to 100; `create_chain` splits more into batches of this size | `dream.MAX_SESSIONS` |
| Stores per mount note | 8 | `mount.mount_note` |
| Mount instructions | 4,096 characters, cut with a marker | `store.MAX_INSTRUCTIONS` |
| Scoped organizer file list | first 400 changed paths | `Dreams._organize` |
| Dream list | 100 | `Dreams.list` |
| Organizer time limit | twice `agent_timeout_s` | `Dreams._organize` |

## Python API

All classes take a `Paths` object from `config.paths()`. Writes that a person or script
makes through the API are recorded with the given `actor`; the default is `api`.

```python
from dream_memory_store.config import paths
from dream_memory_store.store import Stores

stores = Stores(paths())                  # DMS_HOME, or paths(Path("/data/dms"))
store = stores.get("team-wiki")
stores.create_memory(store["id"], "/notes/deploy.md", "Deploy with make release.", actor="script")
```

### config

| Name | Signature | Returns |
|---|---|---|
| `paths` | `paths(home: Path \| None = None) -> Paths` | `Paths` for `home` or `default_home()`, made absolute with `~` expanded and symlinks resolved, directories created. |
| `default_home` | `default_home() -> Path` | `$DMS_HOME` or `~/.local/share/dream-memory-store`. |
| `Paths` | frozen dataclass `Paths(home: Path)` | Properties `db`, `memory_root`, `sessions`, `records`, `git_root`, `locks`; method `ensure() -> Paths`. |

### Stores (`dream_memory_store.store`)

`Stores(paths: Paths)`. `ref` is a store id, slug or name.

| Method | Signature | Returns |
|---|---|---|
| `create` | `create(name: str, description: str = "", metadata: dict \| None = None)` | store dict |
| `get` | `get(ref: str)` | store dict with `mount_path` and `memory_count` |
| `list` | `list(include_archived: bool = False)` | list of store dicts |
| `update` | `update(ref, name=None, description=None, metadata=None)` | store dict; the slug stays |
| `archive` | `archive(ref)` | store dict |
| `delete` | `delete(ref) -> None` | |
| `mount` | `mount(store: dict) -> Path` | the store's directory |
| `repo` | `repo(store: dict) -> StoreRepo` | the store's git repository |
| `list_memories` | `list_memories(ref, path_prefix: str = "/", depth: int = 0)` | list of memory and directory dicts |
| `retrieve` | `retrieve(ref, memory_id=None, path=None)` | memory dict with `content` |
| `create_memory` | `create_memory(ref, path: str, content: str, actor: str = "api")` | memory dict |
| `update_memory` | `update_memory(ref, memory_id: str, content=None, path=None, precondition_sha256=None, actor: str = "api")` | memory dict |
| `delete_memory` | `delete_memory(ref, memory_id: str, actor: str = "api") -> None` | |
| `list_versions` | `list_versions(ref, memory_id=None, limit: int = 100)` | version dicts without content, newest first |
| `retrieve_version` | `retrieve_version(ref, version_id: str)` | version dict with content |
| `redact_version` | `redact_version(ref, version_id: str)` | version dict; rebuilds git |
| `prune_versions` | `prune_versions(ref, older_than_days: int = 30, keep_recent: int = 3) -> int` | number of deleted versions; git unchanged |
| `sync` | `sync(ref, actor: str, message: str = "")` | `{"created", "modified", "renamed", "deleted"}` |
| `clone` | `clone(ref, name: str, description=None, actor: str = "clone")` | new store dict |
| `snapshot` | `snapshot(ref, dest: Path) -> Path` | `dest`, holding a copy of the files |
| `import_dir` | `import_dir(ref, source: Path, actor: str = "import")` | sync result |
| `protect` | `protect(ref, writable: bool) -> None` | |
| `is_protected` | `is_protected(ref) -> bool` | |
| `tag` | `tag(ref, name: str) -> str \| None` | the tagged commit; `None` if the store has no commit yet or git failed |
| `last_change` | `last_change(ref) -> str \| None` | id of the store's newest change |
| `git_log` | `git_log(ref, limit: int = 20)` | list of commit dicts |
| `rebuild_git` | `rebuild_git(ref)` | `{"store", "commits", "head"}` |
| `set_remote` | `set_remote(ref, url: str \| None)` | `{"store", "slug", "remote"}`; `None` removes the remote |
| `push` | `push(ref, force: bool = False)` | `{"store", "remote", "head", "forced"}`; `StoreError` when refused or git fails |
| `pull` | `pull(ref)` | `{"store", "remote", "before", "after", "fast_forward", "synced"}`; `StoreError` when refused, diverged or git fails |
| `lock` | context manager `lock(store_id)` | exclusive `flock` on `locks/<store_id>.lock` |
| `tx` | context manager `tx()` | `begin immediate` … `commit`, rollback on error |
| `writable` | context manager `writable(store_id)` | lifts protection for the duration, then restores it |

Module functions: `slugify(name) -> str`, `sha256(text) -> str`, `norm_path(path) -> str`,
`norm_prefix(prefix) -> str`, `display_url(url) -> str` (a URL without user name and
password), `open_stores(paths) -> Stores`. Constants: `MAX_MEMORIES`,
`MAX_INSTRUCTIONS`.

| Exception | `code` | Raised when |
|---|---|---|
| `StoreError` | `invalid_request` | Base class; invalid input, archived store, live head redaction. |
| `NotFound` | `not_found` | Store, memory or version missing. |
| `Conflict` | `conflict` | A live memory already exists at the path. |
| `PreconditionFailed` | `precondition_failed` | `precondition_sha256` does not match. |
| `LimitExceeded` | `memory_limit_exceeded` | More than 10,000 memories. |

### Sessions (`dream_memory_store.sessions`)

`Sessions(paths: Paths)`.

| Method | Signature | Returns |
|---|---|---|
| `file` | `file(session_id: str) -> Path` | `sessions/<id>.txt` |
| `get` | `get(session_id: str)` | session dict; accepts the `sesn_…` id or the external id; `KeyError` if missing |
| `text` | `text(session_id: str) -> str` | the rendered transcript |
| `list` | `list(source=None, project=None, since=None, limit=None)` | session dicts; `project` matches any part of the project path (`*` = any text), `since` compares `imported_at` |
| `add` | `add(t: Transcript, limits: Limits \| None = None)` | `(session dict, "created" \| "updated" \| "unchanged")` |
| `import_source` | `import_source(source: str, refs=None, since: float \| None = None, project=None, limits=None, exclude: list[str] \| None = None)` | `{"counts", "sessions", "errors"}`; `since` is a POSIX timestamp; `exclude` skips sessions whose project path contains any of its entries, counted as `skipped` |

### Dreams (`dream_memory_store.dream`)

`Dreams(paths: Paths, runner=run_agent)`. Pass another callable as `runner` to replace the
Claude Code agents, as the tests do.

| Method | Signature | Returns |
|---|---|---|
| `create` | `create(store: str, session_ids: list[str], model: str = "sonnet", instructions: str = "", options: DreamOptions \| None = None, organize_only: bool = False)` | dream dict, `pending`; `ValueError` outside 1 to 100 sessions or for an archived store. With `organize_only` (a local extension, used by `dms dream organize`) it takes no sessions, sets `in_place` and `final_organize`, and runs only the final organizer pass; `ValueError` if `session_ids` is not empty |
| `get` | `get(dream_id: str)` | dream dict with `"type": "dream"`; `KeyError` if missing |
| `list` | `list(include_archived: bool = False, limit: int = 20)` | dream dicts, newest first, at most 100 |
| `cancel` | `cancel(dream_id: str)` | dream dict |
| `archive` | `archive(dream_id: str)` | dream dict |
| `create_chain` | `create_chain(store: str, session_ids: list[str], model: str = "sonnet", instructions: str = "", options: DreamOptions \| None = None)` | list of `pending` dream dicts, one per batch of at most 100 sessions in the order given. The first uses `options`; every later one has `in_place=True` and, when `options.in_place` is false, `chain_into` set to the first dream's id. All sessions and the store are checked before any dream is created: `KeyError` for an unknown session, `ValueError` for no session or an archived store |
| `run_chain` | `run_chain(dream_ids: list[str], progress=print, cancel_rest: bool = False)` | every given dream in its current state. Runs `pending` dreams in order, skips `completed` ones, and stops at the first dream that ends otherwise; the rest stay `pending`, or are canceled with `cancel_rest=True` (as `dms nightly` and the migration script do) |
| `run` | `run(dream_id: str, progress=print)` | the finished dream dict; `progress` receives one line per group and organizer pass |
| `analyzed_sessions` | `analyzed_sessions(store: str) -> set[str]` | ids of the sessions already analyzed into `store` (id, slug or name) by dreams whose output it is: all inputs of a completed dream; of a failed or canceled one the first `sum(report.groups[].inputs)` inputs in input order, minus those named in `report.failures` |
| `resume` | `resume(dream_id: str)` | a new `pending` dream over the sessions of a `failed` or `canceled` dream that `analyzed_sessions` of its output store does not contain, in place into that store, with the same model, instructions and options and `options.resumed_from` set; organize-only when none is left; `ValueError` for other statuses, and when none is left of a dream with `final_organize` off (such as an inbox correction dream) |
| `prune_records` | `prune_records(older_than_days: int = 30, dry_run: bool = False)` | `{"dry_run", "older_than_days", "removed": [{"dream", "path", "bytes"}], "bytes"}`; deletes `store-before/` and `inputs/` of dreams that ended before the cut-off |

When `options` is omitted, `create` uses `DreamOptions(analyzer_model=model,
organizer_model=model)`. Otherwise the analyzers and organizer run on the models in
`options`; `model` is only recorded on the dream.

#### DreamOptions

| Field | Type | Default | Meaning |
|---|---|---|---|
| `analyzer_model` | str | `"sonnet"` | Model of every analyzer. |
| `organizer_model` | str | `"sonnet"` | Model of every organizer pass. |
| `group_size` | int | `20` | Analyzers per group. |
| `parallel` | int | `4` | Analyzers at the same time. |
| `organize_every` | int | `0` | Changed memories between scoped organizer passes; `0` only at the end. |
| `in_place` | bool | `False` | Write into the input store, after tagging its HEAD `pre-dream/<id>` (or copying it to `store-before/` without git). |
| `output_name` | str or None | `None` | Name of the new output store. |
| `agent_timeout_s` | int | `1800` | Seconds per analyzer; the organizer gets twice this. |
| `final_organize` | bool | `True` | Run the final organizer pass. Not exposed on the command line. |
| `wait_on_limit` | bool | `True` | On a usage-limit error, sleep until the reset time in the message (plus 120 s; 15 min if none is given) and retry, at most three times. `--no-limit-wait` sets it to `False`. |
| `max_limit_wait_s` | int | `21600` | Longest single wait; a later reset ends the agent as failed. |
| `keep_inputs` | bool | `False` | Keep `records/<dream>/inputs/` after the dream ends. `--keep-inputs` sets it. |
| `resumed_from` | str or None | `None` | Set by `resume`: the failed or canceled dream this one continues. |
| `chain_into` | str or None | `None` | Set by `create_chain` on the later dreams of a chain without `in_place`: the first dream's id. When the dream starts it dreams in place into that dream's output store and records that store in its `inputs`; `internal_error` if the first dream has no output store. `resume` clears it once the store is known. |

#### Usage

| Field | Meaning |
|---|---|
| `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens` | Sums over all agents. |
| `cost_usd_list_price` | Sum of the cost each agent reported, at list price. |
| `agents` | Number of agent runs. |
| `seconds` | Sum of the agents' wall time. |
| `models` | Model ids the agents actually used. |
| `permission_denials` | Tool uses the permission rules refused. |

#### Dream report

| Field | Meaning |
|---|---|
| `inputs_expected`, `inputs_processed` | Sessions given and sessions whose analyzer succeeded. |
| `failures` | `[{"input", "reason"}]` per failed analyzer. |
| `groups` | `[{"group", "inputs", "pages_changed"}]`. |
| `organizer_passes` | `[{"label", "ok", "scope", "pages_changed", "error"}]`. |
| `organized`, `index_entries`, `changes` | Outcome of the final organizer pass, as the organizer reported it. |
| `stubs_removed` | Paths of deleted `MOVED TO` stubs. |
| `index_entries_counted` | Entries counted in `_index.md`; null if the file is missing. |
| `denials` | `[{"agent", "tool", "input"}]`: each refused tool call, `agent` as `analyzer-<NNN>-<session>` or `organizer-<label>`, `input` cut to 300 characters; at most 100 (`dream.MAX_REPORTED_DENIALS`). Missing in reports from before this field. |
| `protected` | `{"paths", "restored"}`: the fixed files of the dream and each one written back, as `{"path", "stage", "was"}` with `was` `changed` or `deleted`. |
| `audit` | `dms store audit` of the output store after the agents, with `new` on each secret and dead link the dream added, `new_secrets`, `new_dead_links` and `contacts_before`. |
| `restore_point` | In-place dreams only. `{"type": "git_tag", "tag": "pre-dream/<id>", "commit", "change"}`, where `change` is the `memchg_…` id at the tag, or `{"type": "snapshot", "path"}` when the store was copied to `store-before/`. |
| `store_rules` | Only when the store has standing rules: `{"file", "sha256"}` of the `instructions/<slug>.md` the agents got. |

### Mounts (`dream_memory_store.mount`)

| Name | Signature | Returns |
|---|---|---|
| `Mount` | dataclass `Mount(store: str, access: str = "read_only", instructions: str = "", preload: str \| None = None)` | |
| `mount_note` | `mount_note(stores: Stores, mounts: list[Mount]) -> str` | the note; `ValueError` for more than 8 mounts |
| `index_line` | `index_line(mount_path) -> str` | the note's line about a store's `_index.md`: entries, size, group indexes, and a hint to grep it above 20 KB |
| `session_start` | `session_start(stores, mounts, client: str = "claude") -> str` | the note wrapped for the client's SessionStart hook; `{}` without mounts |
| `session_start_output` | `session_start_output(client: str, note: str) -> str` | `hookSpecificOutput.additionalContext` for `claude` and `codex`, `{"injectSteps": [{"ephemeralMessage": …}]}` for `agy`, `{}` for an empty note; `ValueError` for another client |
| `commit` | `commit(stores, mounts, hook_input: str = "", client: str = "claude") -> str` | syncs `read_write` mounts with actor `session:<id>`; returns `{"suppressOutput": true}` for `claude`, `{}` for the others |
| `read_payload` | `read_payload(hook_input: str) -> dict` | the hook event from standard input; anything that is not a JSON object counts as `{}` |
| `payload_cwd` | `payload_cwd(payload: dict) -> str \| None` | `cwd`, or the first entry of `workspacePaths` (Antigravity) |
| `payload_session` | `payload_session(payload: dict) -> str` | `session_id`, or `conversationId` (Antigravity), else `unknown` |
| `claude_session_start` | `claude_session_start(stores, mounts) -> str` | `session_start(stores, mounts, "claude")` |
| `claude_commit` | `claude_commit(stores, mounts, hook_input: str = "") -> str` | `commit(stores, mounts, hook_input, "claude")` |
| `claude_permissions` | `claude_permissions(stores, mounts) -> dict` | settings snippet |

`CLIENTS` is `("claude", "codex", "agy")`.

`Mount.instructions` is available only from Python; on the command line the instructions
come from the preload file.

### Install (`dream_memory_store.install`)

| Name | Signature | Returns |
|---|---|---|
| `install` | `install(paths, stores, mounts: list[Mount], *, target: str, settings: Path, uninstall=False, dry_run=False, base: list[str] \| None = None, routed=False) -> dict` | the result `dms install` prints. `target` is `claude`, `codex` or `agy`; `base` replaces the command prefix from `dms_command`; with `routed`, `mounts` are all entries of `mounts.json` and the hooks carry no `--store` |
| `install_claude` | `install_claude(paths, stores, mounts, *, settings: Path, uninstall=False, dry_run=False, base=None, routed=False) -> dict` | `install` with `target="claude"` |
| `settings_path` | `settings_path(scope: str, project_dir=None, settings=None, target: str = "claude") -> Path` | the settings or hooks file of `target` for `user` or `project` scope, or `settings`; `ValueError` for `agy` with `project` scope |
| `dms_command` | `dms_command(home: Path, *, argv0=None, executable=None) -> list[str]` | the absolute command prefix a hook uses, with `--home` for a non-default home |
| `hook_commands` | `hook_commands(base, mounts, client: str = "claude", routed: bool = False) -> dict` | `{"SessionStart": str, "Stop": str \| None}`; `Stop` only when a mount is `read_write`. `claude` without `routed` writes `hook claude-session-start`/`claude-commit`, every other case `hook session-start`/`commit --client <client>`; with `routed` no `--store` |
| `merged_mounts` | `merged_mounts(specs: list[Mount]) -> list[Mount]` | one mount per store, `read_write` if any entry writes to it |
| `merge` | `merge(data: dict, commands: dict, rules: dict, memory_root: Path) -> dict` | settings with the previous own entries replaced (Claude Code, Codex) |
| `strip_own` | `strip_own(data: dict, memory_root: Path) -> dict` | settings without the own entries |
| `merge_agy` | `merge_agy(data: dict, commands: dict) -> dict` | Antigravity hooks with the entry `dream-memory-store` replaced: `enabled`, and per event one command with a 30-second `timeout` |
| `strip_agy` | `strip_agy(data: dict) -> dict` | Antigravity hooks without the entry `dream-memory-store` |
| `is_own_command` | `is_own_command(command) -> bool` | whether a hook command was written by `dms install` |

Constants: `TARGETS` (`("claude", "codex", "agy")`) and `AGY_KEY` (`"dream-memory-store"`).

### Routes (`dream_memory_store.routes`)

| Name | Signature | Returns |
|---|---|---|
| `Route` | dataclass `Route(project: str, stores: list[str])` | |
| `Routes` | dataclass `Routes(routes: list[Route] = [], default: list[str] = [])` | |
| `Routes.select` | `select(cwd: str \| Path \| None) -> list[str]` | the mount arguments for a session in `cwd`: the route whose `project` appears there as whole path segments, the longest if several match; `default` when none does |
| `Routes.all_specs` | `all_specs() -> list[str]` | every mount argument in the file, `default` first, then the routes in order |
| `parse` | `parse(data: object, source: str = "mounts.json") -> Routes` | `ValueError` when `data` is not an object, `routes` is not a list, a route lacks a non-empty `project`, a list is not a list of mount arguments, or holds more than 8 |
| `load` | `load(home: Path) -> Routes` | the routes of `home`; an empty `Routes` when the file is missing; `json.JSONDecodeError` when it is not valid JSON |
| `routes_path` | `routes_path(home: Path) -> Path` | `home/mounts.json` |

`ROUTES_FILE` is `"mounts.json"`.

`config.builtin_home() -> Path` returns `~/.local/share/dream-memory-store`, the home used
when neither `--home` nor `DMS_HOME` is given.

### Doctor (`dream_memory_store.doctor`)

| Name | Signature | Returns |
|---|---|---|
| `run_checks` | `run_checks(paths, stores, *, claude=None, find_claude=None, env=None, alive=pid_alive) -> list[Check]` | every check in order. `claude(args) -> (exit code, stdout)` replaces the CLI calls, `find_claude()` the lookup of the binary, `env` the environment, `alive(pid)` the process check; tests pass fakes |
| `Check` | dataclass: `name`, `status` (`ok`, `warn`, `fail`), `detail`, `fix` | |
| `report` | `report(checks, as_json=False) -> str` | the text or JSON output |
| `run_claude` | `run_claude(args, timeout=30) -> tuple[int, str]` | runs `claude` with `runner.child_env()` |
| `pid_alive` | `pid_alive(pid) -> bool` | |

Thresholds: `MIN_FREE_BYTES` (1 GB) and `WARN_MEMORIES` (9,000).

### Evaluation (`dream_memory_store.evaluate`)

| Name | Signature | Returns |
|---|---|---|
| `Evaluator` | `Evaluator(paths, stores=None, runner=run_claude)` | `runner(system, message, model, extra, cwd) -> dict` answers and grades; tests pass a fake |
| `Evaluator.run` | `run(questions: list[dict], opts: EvalOptions, resume: dict \| None = None, questions_name: str = "", progress=print)` | `{"summary", "results", "history"}`; appends the history line |
| `Evaluator.history` | `history(store: str \| None = None)` | the rows `dms eval history` prints |
| `Evaluator.domain_stores` | `domain_stores(domain, opts)` | the store dicts the `dms` system mounts for a domain |
| `evaluate_file` | `evaluate_file(paths, stores, questions_file, opts, *, resume_file=None, out_file=None, runner=run_claude, progress=None)` | `{"summary", "out", "history"}`; writes the results file |
| `run_claude` | `run_claude(system, message, model, extra, cwd) -> dict` | one isolated `claude -p` call: `ok`, `answer`, `error`, `cost_usd`, `turns`, `input_tokens`, `output_tokens`, `seconds`, `denials` |
| `load_questions`, `parse_store_map`, `summarize` | | helpers |

`EvalOptions` fields: `systems` (`["dms"]`), `runs` (`1`), `parallel` (`3`), `model`
(`"sonnet"`), `persona` (`"You are an assistant."`), `mcp_python` (`"python3"`),
`store_map` (`{}`), `default_store` (`None`; the store for domains that name none, set by
`dms nightly`).

### Runner (`dream_memory_store.runner`)

| Name | Signature | Returns |
|---|---|---|
| `run_agent` | `run_agent(*, system_prompt, message, cwd, model, write_dirs, read_dirs, tools=FILE_TOOLS, timeout_s=1800, log_path=None, register_pid=None)` | `AgentResult` |
| `AgentResult` | dataclass: `ok`, `text`, `usage`, `cost_usd`, `models`, `turns`, `seconds`, `error`, `denials` | |
| `extract_json_object` | `extract_json_object(text: str) -> dict \| None` | the last JSON object in the text |
| `child_env` | `child_env() -> dict` | the agents' environment |
| `claude_binary` | `claude_binary() -> str` | path of the Claude Code CLI; `RuntimeError` if missing |

`FILE_TOOLS` is `("Read", "Write", "Edit", "Glob", "Grep")`; `READ_TOOLS` is
`("Read", "Glob", "Grep")`.

### Inbox (`dream_memory_store.inbox`) and store rules (`dream_memory_store.instructions`)

| Name | Signature | Returns / effect |
|---|---|---|
| `Inbox` | `Inbox(paths: Paths, runner=None, progress=print, model: str = "sonnet", parallel: int = 3, protect: list[str] \| None = None, max_cost: float \| None = None)` | The inbox of every store under one home. `runner` defaults to `runner.run_agent`. `protect`: extra fixed files, as `--protect`. `max_cost`: one cost limit in US dollars for everything this object runs; `spent` holds what its dreams cost so far. |
| `Inbox.plan_store` | `plan_store(slug: str) -> dict` | What `run_store` would do, as `dms inbox plan` prints it. |
| `Inbox.run_store` | `run_store(slug: str) -> bool` | Recovers the store's stale dreams, then removals, corrections and plain notes; `False` when a dream did not complete, a note was rejected or not applied, or the cost limit left notes behind. |
| `Inbox.fixed` | `fixed(store: dict) -> set[str]` | The store's fixed files: the paths `mounts.json` preloads from it plus `protect`. |
| `inbox_stores` | `inbox_stores(root: Path) -> list[str]` | The inbox folder names under `root`, without those starting with `_` or `.`. |
| `run_inboxes` | `run_inboxes(inbox: Inbox, names: list[str], plan: bool = False) -> tuple[bool, dict]` | Runs (or plans) each store; an error of one store goes to `inbox.progress` and the others still run. Returns whether all went well, and the plans. |
| `parse_note` | `parse_note(path: Path) -> Note` | `Note(path, action, targets, reason, errors)`; `action` is `note`, `remove` or `correct`. |
| `store_rules` | `store_rules(paths, stores, store: dict) -> StoreText \| None` | The store's `instructions/<slug>.md`, following `metadata.cloned_from`; `ValueError` above 16,000 bytes. |
| `inbox_instructions` | `inbox_instructions(paths, store: dict) -> StoreText \| None` | The store's `instructions/<slug>.inbox.md`. |

`Stores.delete_memory` takes an optional `reason`, written into the body of the change and of
its git commit.

### Transcripts and adapters

| Name | Signature |
|---|---|
| `transcript.Transcript` | dataclass: `source`, `external_id`, `title`, `agent`, `model`, `project`, `origin`, `created_at`, `updated_at`, `threads`, `notes`, `raw_text`, `verbatim`, `metadata`; property `is_empty` |
| `transcript.Thread` | dataclass: `id="primary"`, `agent="agent"`, `primary=True`, `events` |
| `transcript.Event` | dataclass: `kind` (`user`, `agent`, `tool_call`, `tool_result`, `thread_sent`, `thread_received`, `event`), `text`, `name`, `fields`, `ref`, `is_error` |
| `transcript.Limits` | dataclass: `tool_result_chars=3000`, `tool_call_chars=2000`, `message_chars=12000` |
| `transcript.render` | `render(t: Transcript, session_id: str, limits: Limits \| None = None) -> str` |
| `transcript.scrub` | `scrub(text: str) -> str` |
| `adapters.Adapter` | frozen dataclass: `name`, `description`, `discover(since: float \| None) -> Iterable[str]` or `None`, `load(ref: str) -> list[Transcript]` |
| `adapters.ADAPTERS` | `dict[str, Adapter]`, the registered sources |
| `adapters.get` | `get(name: str) -> Adapter`; `KeyError` for an unknown source |

### ids

| Name | Signature |
|---|---|
| `new_id` | `new_id(prefix: str) -> str` |
| `now` | `now() -> str`, current UTC time as ISO 8601 with `Z` |
