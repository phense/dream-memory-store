---
id: C-100
title: Troubleshooting
type: troubleshooting
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-050, C-060]
assets: []
last_reviewed: unreviewed
summary: Symptoms seen in real use, from failed dreams and permission denials to read-only stores, full disks and sessions that start without their memory, each with a first check and a fix.
---

# Troubleshooting

Run `dms doctor` first:

```bash
dms doctor
```

It checks the Claude Code CLI and its version, the login (or the token file and its mode),
whether `ANTHROPIC_API_KEY` is set but ignored, git, whether `DMS_HOME` is writable, the free
space there and in the temporary directory, and for every store its git repository,
uncommitted files, memory count and the size of `_index.md`. If `DMS_HOME/mounts.json`
exists, it checks that the file parses and names only existing stores. It also finds dreams
recorded as `running` whose process is gone. Each line starts with `ok`, `warn` or `fail`; a `warn` or
`fail` line is followed by a `fix:` line, and the command exits with 1 if any check fails.
`dms doctor --json` prints the same as JSON. Most entries below start from one of these
lines.

The entries are grouped by what you were doing when the problem appeared. Each one starts
with what you see. Most problems leave your data intact: a failed dream keeps its partial
output, and every change that was recorded is in the store's versions and git history.

Two commands give the facts for almost every entry:

```bash
dms dream get <dream id>          # status, error, report.failures, usage
dms store log team-wiki --limit 5 # the latest commits of the store
```

Each dream also keeps a folder `DMS_HOME/records/<dream id>/` with its report
(`report.json`) and one log per agent in `logs/`. A dream started with `--detach` writes its
progress to `DMS_HOME/records/<dream id>.log`.

## Running dreams

### T-01: Every analyzer fails and the reasons mention logging in or authentication

**What you see.** The dream ends with `"status": "failed"` and the error type
`inputs_not_processed`. In `report.failures`, every input has a reason that talks about
logging in, authentication, or an invalid key.

**What it usually means.** The dream agents could not use a Claude account. This happens
most often when the dream runs where nobody logged in to Claude Code: under cron, in a
systemd unit, or on a fresh machine. Nothing was written to the store.

**Check this first.**

1. Open a shell as the same user that runs the dream, with the same environment.
2. Run `claude -p "say ok"`.

If this also fails, the login is the cause. If it answers, check whether the dream used to
rely on `ANTHROPIC_API_KEY`: `dms` removes that variable from the agents' environment.

**Fix.**

- To use your subscription without an interactive login:
  1. Run `claude setup-token` and copy the token it prints.
  2. Save it in `~/.config/dream-memory-store/claude-oauth-token`, or in another file whose
     path you put into `DMS_CLAUDE_TOKEN_FILE`.
  3. Make the file readable only for you: `chmod 600 ~/.config/dream-memory-store/claude-oauth-token`.
- To bill the API key instead, set `DMS_USE_API_KEY=1` in the environment of the dream.

Then continue the failed dream with `dms dream resume <dream id> --wait`. It runs a new
dream over the sessions that were not analyzed, in the same output store.

**Confirm it is resolved.** The new dream ends with `"status": "completed"`, and
`report.inputs_processed` equals `report.inputs_expected`.

### T-02: The dream fails at once with "claude CLI not found"

**What you see.** The dream ends with `"status": "failed"`, error type `internal_error`, and
the message `RuntimeError: claude CLI not found; install Claude Code or set DMS_CLAUDE_BIN`.

**What it usually means.** The `claude` command is not on the `PATH` of the process that runs
the dream. Cron jobs often have a much shorter `PATH` than your shell.

**Check this first.** In your shell, run `command -v claude` and note the path.

**Fix.** Set `DMS_CLAUDE_BIN` to that path in the dream's environment, for example at the top
of the crontab: `DMS_CLAUDE_BIN=/home/you/.local/bin/claude`. Or install Claude Code if the
command was not found at all.

**Confirm it is resolved.** A new dream no longer fails with this message, and
`dms dream get <id>` shows `usage.agents` above 0.

### T-03: The dream report shows permission denials

**What you see.** `dms dream get <id>` shows `usage.permission_denials` above 0. The dream
may still be `completed`, or some inputs are listed in `report.failures`.

**What it usually means.** An agent tried to read or write a path outside the paths it is
allowed to use, and Claude Code refused it. The most common case seen in real use: the agent
dropped the store's directory from a path and wrote to `…/memory/deploy.md` instead of
`…/memory/team-wiki/deploy.md`. The task message of every agent now spells out the full path
prefix, which made this rare. A few denials are harmless: the agent gets a refusal and tries
again with the right path. Claude Code refused the call, so no file outside the store was
changed.

**Check this first.** Read the refused calls in the dream's report:

```bash
dms dream get <dream id> | jq -c '.report.denials[]'
```

Each line names the agent (`analyzer-<NNN>-<session>` or `organizer-<label>`), the tool and
the first 300 characters of its input. The report lists at most 100; the count in
`usage.permission_denials` is always complete. Dreams that ran before the report had this
field keep the details only in the agent logs:

```bash
cd "$DMS_HOME/records/<dream id>/logs"
for f in *.json; do jq -r .stdout "$f" | jq -c --arg f "$f" '{f: $f, d: .permission_denials}' 2>/dev/null; done
```

**Causes not yet confirmed.** Real dreams have reported 2 to 7 denials each, but the logs at
hand when this entry was written showed none, so the cause of those is still open. The
candidates, in the order to rule them out:

- A path without the store's directory, as above.
- A read outside the allowed folders: a Glob or Grep on the parent folder `DMS_HOME/memory/`
  or on another store, for example to look for related files. Reads inside the store and the
  analyzer's own inputs folder are allowed.
- A write into the read-only inputs folder, for example a note next to the transcript.
- An organizer that tries to open a transcript: organizers get no access to the inputs.

`report.denials` tells which of these it was. None of them calls for wider rules: each one is
refused as intended. If one pattern shows up in many dreams, open an issue with the
`report.denials` lines (remove anything private first) so the task messages can steer the
agents away from it.

A data directory given as a relative path (`dms --home ./data`) or through a symlink is
resolved to its absolute, real path before use, so the paths in the task messages always
match the allow rules, and git works with a relative `--home`.

**Fix.**

- Paths that only miss the store directory, and a dream that completed: nothing to do.
- Inputs listed in `report.failures`: run `dms dream resume <dream id> --wait`. It dreams over
  exactly the sessions that were not analyzed, in the same output store. The input file
  names in `report.failures` have the form `001-sesn_…txt`; the part after the number is the
  session id.
- Many denials for paths that have nothing to do with the store: check whether your dream
  `--instructions` ask the agents to read or write somewhere else. Agents can only use the
  store and their own transcript.

**Confirm it is resolved.** The next dream ends `completed` with `report.failures` empty.

### T-04: A dream stays in "running" after a crash or reboot

**What you see.** `dms dream get <id>` shows `"status": "running"` long after the machine
restarted or the process was killed, and nothing changes.

**What it usually means.** The process that ran the dream ended before it could record the
end. The dream record still says `running`. Files the agents had already written may be in
the store directory without being recorded as versions.

**Check this first.** Run `dms doctor`. A line `fail  dream <id>: recorded as running, but
process <pid> is gone` confirms it. `dms nightly` fixes this itself for its store before each
run (see `recovered` in its output); to keep a dream you start by hand from dying with its
terminal, start it with `--detach`. By hand: take the `pid` from `dms dream get <id>` and run
`ps -p <pid>`. If no process is listed, the dream is no longer running.

**Fix.**

1. Mark the dream as ended:

   ```bash
   dms dream cancel <dream id>
   ```

   The status becomes `canceled`. If the process was still alive, this also stops it.
2. Record what the agents wrote before the crash:

   ```bash
   dms store sync <output store> --actor recovery
   ```

   For an in-place dream, the output store is the input store. The state from before the
   dream is the git tag `pre-dream/<dream id>` (or, without git, the copy in
   `DMS_HOME/records/<dream id>/store-before/`); to go back to it, see
   [Undo an in-place dream](05-running-dreams.md#undo-an-in-place-dream). A crashed dream
   also leaves its copied transcripts in `DMS_HOME/records/<dream id>/inputs/`;
   `dms dream prune-records` removes them once the dream is 30 days old.
3. Continue the dream. A canceled dream cannot be run again, but it can be resumed:

   ```bash
   dms dream resume <dream id> --wait
   ```

   The new dream takes the sessions of the analyzer groups the crashed dream had not
   finished and writes into the same output store, in place. See
   [Resume a failed or canceled dream](05-running-dreams.md#resume-a-failed-or-canceled-dream).

**Confirm it is resolved.** `dms dream list` shows the old dream as `canceled` and the new one
as `completed`; its `options.resumed_from` names the old dream.

### T-04a: A dream seems stuck and the log says "usage limit reached"

**What you see.** The dream has been `running` for a long time and the log's last line reads
`usage limit reached; waiting N min (You've hit your 5-hour limit · resets …)`.

**What it means.** Nothing is wrong. Your Claude plan's usage limit is reached, and the dream
waits for the reset time in that message, then retries the agent. Your interactive Claude Code
sessions hit the same limit, because they share the account.

**What to do.** Wait, or cancel with `dms dream cancel <dream-id>` and continue later with
`dms dream resume <dream-id> --wait`; sessions from finished analyzer groups are not analyzed
a second time. A dream created with `--no-limit-wait` fails at the limit instead of waiting;
resume it the same way once the limit has reset. To spend less of the limit at once, lower
`--parallel`.

### T-05: "No space left on device" during a dream or an import

**What you see.** A dream fails with an error such as `OSError: [Errno 28] No space left on
device`, agents fail with the same message, or `dms session import` stops with it. On a
machine with a small `/tmp`, other programs fail at the same time.

**What it usually means.** The disk that holds `DMS_HOME`, or the temporary directory, is
full. Every dream adds to `DMS_HOME/records/`: one log per agent, and a copy of its input
transcripts while it runs. The copy stays when the dream ran with `--keep-inputs` or its
process was killed. In-place dreams on a machine without git, and in-place dreams from before
the `pre-dream/` tags, also left a copy of the whole store in `store-before/`. A dream that
writes a new output store copies the store and its git history.

**Check this first.**

```bash
df -h "$DMS_HOME" /tmp
du -sh "$DMS_HOME"/* | sort -h
```

**Fix.**

- Leftover inputs and store copies: see what dreams that ended more than 30 days ago still
  hold, then remove it. Lower the age with `--older-than-days`:

  ```bash
  dms dream prune-records --dry-run
  dms dream prune-records --older-than-days 7
  ```

  To remove a whole records folder by hand, make its read-only input folder writable first:

  ```bash
  chmod -R u+w "$DMS_HOME/records/<dream id>" && rm -rf "$DMS_HOME/records/<dream id>"
  ```

- `DMS_HOME` on a disk that is too small: move the directory to a larger disk, then set
  `DMS_HOME` (or pass `--home`) everywhere `dms` runs. Mount notes and permission rules hold
  absolute paths, so generate them again and replace the old ones (see
  [Giving your agents the memory](06-mounting-memory.md)).
- A small `/tmp`: point `TMPDIR` at a directory on a larger disk in the environment that
  starts the dream; the agents inherit it.

**Confirm it is resolved.** `df -h` shows free space, and a new dream completes.

## Stores and history

### T-06: A write fails with "memory_limit_exceeded"

**What you see.** A `dms memory create` or `dms store sync` prints an error of type
`memory_limit_exceeded`, for example
`store memstore_… would exceed 10000 memories; prune or dream first`. A dream fails with
`LimitExceeded` in its error message, or a Claude Code session's commit hook reports it.

**What it usually means.** A store holds at most 10,000 memories, the same limit as in
Managed Agents. Every file in the store directory counts, including files that are not
Markdown. Existing memories stay readable and editable; only new files are refused.

**Check this first.** Run `dms store get team-wiki` and read `memory_count`. Then look at
where the files are:

```bash
dms memory list team-wiki --depth 1
```

**Fix.**

- Delete what is stale or redundant with `dms memory delete team-wiki <mem_id>`, or remove
  files from the directory and run `dms store sync team-wiki --actor cleanup`.
- Split the store: create a second store for one topic, copy that topic's files into it with
  `dms store import`, then delete them from the first store. Mount both.
- `dms version prune` does not help here: it removes old versions, not memories.

**Confirm it is resolved.** `memory_count` is below 10,000 and the write succeeds.

### T-07: "git history of team-wiki not updated"

**What you see.** A command or a dream prints
`dream-memory-store: git history of team-wiki not updated: …` on standard error. The command
itself succeeded.

**What it usually means.** The change was recorded as versions, but the git commit failed.
The next commit stages the whole store directory, so the history catches up by itself. This
warning alone is no reason to act.

**Check this first.** Read the reason after the colon, and run `git --version` to confirm
git is installed.

**Fix.**

- git missing: install it. The next write commits everything that is pending.
- The reason mentions `index.lock`: a git process ended abruptly. If no git process is
  running, delete `DMS_HOME/git/team-wiki.git/index.lock`.
- The warning repeats on every write, or you want the history to line up exactly with the
  versions: run `dms store git-rebuild team-wiki`.

**Confirm it is resolved.** The next write prints no warning, and
`dms git team-wiki status --short` prints nothing.

### T-07a: git fails with "Invalid path" after moving the data directory

**What you see.** You moved `DMS_HOME` to another directory or machine, or mirror a store's
repository `DMS_HOME/git/team-wiki.git` elsewhere. A plain git command on that repository,
for example a fetch or clone over SSH, fails with `Invalid path '/home/<old user>/…'`.
`dms` itself keeps working.

**What it usually means.** The repository was created by an earlier version that left the
store's directory as an absolute path in its config (`core.worktree`). `dms` passes the
directory on every git call and does not need the setting, but plain git uses it, and after
a move the path no longer exists.

**Check this first.**

```bash
git --git-dir "$DMS_HOME/git/team-wiki.git" config --get core.worktree
```

A path in the output confirms it. No output means the cause is elsewhere.

**Fix.** Current versions remove the setting whenever they write to the store's repository,
so the next write heals it: a dream, a `dms memory` write, `dms store remote`, or a
`dms store sync` that finds changes. A sync without changes does not commit and leaves the
setting in place. To remove it now:

```bash
dms git team-wiki config --unset-all core.worktree
```

**Confirm it is resolved.** The `git config --get core.worktree` above prints nothing, and
the fetch or clone that failed succeeds.

### T-08: An agent cannot write to a store

**What you see.** A Claude Code session with a `read_write` mount reports `Permission denied`
or `EACCES` when it writes to the store, or Claude Code refuses the write. Or
`dms memory create` prints `memory store memstore_… is archived (read-only)`.

**What it usually means.** One of three things, most likely first:

1. The store's directory is protected (files `0444`, directories `0555`) by
   `dms store protect`, or an archived store. Lift it with
   `dms store protect team-wiki --writable` unless the store is archived.
2. The mount is `read_only`: the hook or the permission rules still say so, and Claude Code
   applies the deny rules.
3. The store is archived. Archiving is one-way.

**Check this first.**

```bash
ls -ld "$(dms store get team-wiki | jq -r .mount_path)"
dms store get team-wiki | jq .archived_at
```

`dr-xr-xr-x` means cause 1. A date in `archived_at` means cause 3. Otherwise check the hook
command and the `deny` list in your Claude Code settings for cause 2.

**Fix.**

- Cause 1: run `dms store protect team-wiki --writable`. The store stays writable after later
  dreams, `dms nightly` included, because a dream restores the protection the store had
  before it started.
- Cause 2: run `dms install` again with the new access and every other store you mount,
  for example `dms install --claude --store team-wiki:read_write`. It replaces the hooks and
  the permission rules it wrote earlier, the old `deny` rule included. With routes, change the
  entry to `team-wiki:read_write` in `DMS_HOME/mounts.json` and run
  `dms install --claude --routes`, because the permission rules are written at install time.
- Cause 3: make a writable copy with its history, `dms store clone team-wiki team-wiki-2`,
  and mount the copy.

`dms memory` commands write to protected stores and keep the protection; only archived
stores refuse them.

**Confirm it is resolved.** Let the agent write one file, then run
`dms store log team-wiki --limit 1`. With the `claude-commit` hook in place, the newest commit
has the actor `session:<id>`.

## Mounting

### T-09: A session starts without the memory

**What you see.** Asked "Which memory stores do you have?", a new Claude Code, Codex or
Antigravity session knows of none, or the session starts with a line such as
`⚠️ Dream-Memory-Store: NotFound: memory store not found: team-wiki` instead of the mount
note.

**What it usually means.** A hook never blocks a session: when the `SessionStart` hook hits
an error, it puts that one warning line into the session, writes the same message to
standard error and exits with 0. No warning and no note means one of these:

1. The hook found no stores. With `--routes` the hooks carry no store list, and a working
   directory that no route in `DMS_HOME/mounts.json` matches gets `default`; when that is
   empty too, the hook prints `{}` and the session starts without a note.
2. The hook did not run, or its command failed before `dms` started: a hand-written hook
   calls `dms` by name and the hook's `PATH` does not include it, or the `dms` the hook
   points at was moved. Codex skips hooks it has not been told to trust; in a non-interactive run it
   does so without a message.

With a warning line, the message names the problem: an unknown store (often because the hook
uses a different data directory), a misspelled access, more than 8 stores, or a broken
`mounts.json`.

**Check this first.** With routes, ask which stores the project gets:

```bash
dms routes --cwd ~/projects/my-app
```

An empty `stores` list is cause 1. Otherwise run the exact command from the hook in a
terminal; `dms install --dry-run` with the same options prints it under `hooks`:

```bash
echo '{"cwd": "'"$HOME"'/projects/my-app"}' | dms hook session-start --client codex
```

A working command prints one JSON line: `hookSpecificOutput` for Claude Code and Codex,
`injectSteps` for Antigravity (`--client agy`, whose event names the project in
`workspacePaths`). The warning line shows up in that output, and the bare message on
standard error.

**Fix.**

- Empty `stores`: add a route for the project, or a `default`, to `mounts.json`. Check that
  `project` appears in the working directory as whole path segments. The next session picks
  up the change. For Claude Code, run `dms install --claude --routes` again if the route names
  a store the file did not name before, so the permission rules cover it.
- `command not found`: run `dms install` again from the `dms` you want the hooks to use. It
  writes the absolute path of the running `dms`.
- `memory store not found`: check the name with `dms store list`. If your data directory is
  not the default, run `dms --home <dir> install …` so the hook commands carry `--home`.
- `access must be read_only or read_write`: correct the second part of the mount
  specification.
- `at most 8 memory stores per session`, or `has more than 8 stores` from `mounts.json`:
  mount fewer stores.
- A `JSONDecodeError` or a message naming `mounts.json`: fix the file; `dms doctor` shows the
  same error in its `routes` line.
- Codex runs no hooks: `dms doctor` names untrusted ones in its `codex hooks` line. Run the
  install again with `--trust` (`dms install --codex --routes --trust`), or start `codex` once
  in a terminal and approve the hooks when it asks. `dms install --codex` reminds you in
  `next` whenever it changes the file.

**Confirm it is resolved.** A new session names `team-wiki` and its path when asked.

## If it is still not working

Open an issue at
[github.com/phense/dream-memory-store](https://github.com/phense/dream-memory-store/issues)
and include:

- the version (`pip show dream-memory-store`, currently 0.1.0) and the output of
  `claude --version`,
- the command you ran and the error message,
- for a dream, the output of `dms dream get <dream id>` without the `instructions`.

Agent logs and `report.json` can contain text from your sessions. Read them before you attach
them, and remove anything private.
