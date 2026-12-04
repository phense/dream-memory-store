---
id: C-060
title: Giving your agents the memory
type: task
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-050]
assets: []
last_reviewed: unreviewed
summary: Mount memory stores in Claude Code, Codex and Antigravity with SessionStart hooks, pick the stores per project with routes, and commit what sessions write.
---

# Giving your agents the memory

## Goal

Every new agent session knows where the `team-wiki` store is, reads its `_index.md` first,
and either leaves the store alone (`read_only`) or has what it writes recorded as versions
and a git commit (`read_write`).

In Claude Managed Agents, attaching a store to a session mounts it as a directory and adds a
short note about it to the system prompt
([upstream memory docs](https://platform.claude.com/docs/en/managed-agents/memory)).
Dream-Memory-Store does the same with files on your machine: the store already is a
directory under `DMS_HOME/memory/<slug>/`, and `dms` produces the mount note that tells the
agent about it.

## Before you start

- A store with content, for example the result of [Running dreams](05-running-dreams.md).
  `dms store list` shows its name, slug and `mount_path`.
- Decide on the access for each store:
  - `read_only`: the agent reads; only dreams change the store. This is the default.
  - `read_write`: the agent may also write into the directory, and those writes become
    versions attributed to the session.
- For the hand-written settings further down: `dms` must be on the `PATH` that Claude Code
  hooks see. If you installed it into a virtual environment, use the absolute path to the
  `dms` executable in the hook commands. If your data directory is not the default
  `~/.local/share/dream-memory-store`, add `--home <dir>` to every `dms` command in a hook,
  or make sure `DMS_HOME` is set in the environment Claude Code starts from.
  `dms install --claude` does both for you.

### How a mount is written

Each `--store` argument has the form `store[:access[:preload-path]]`:

| Argument | Meaning |
|---|---|
| `team-wiki` | `read_only`, nothing preloaded |
| `team-wiki:read_write` | the session may write into the store |
| `team-wiki:read_only:/_pinned.md` | read-only, and the text of `/_pinned.md` goes into the mount note |

`store` can be the store's name, slug or `memstore_…` id. An empty access means `read_only`;
any value other than `read_only` or `read_write` stops the command with an error. You can
repeat `--store` up to
8 times; with a ninth store the command fails with `at most 8 memory stores per session`.

### What the mount note contains

The mount note opens with one paragraph that tells the agent to read the stores with its file
tools, to start with each store's `_index.md` (or, in a store with group indexes, with the
group that fits), and to re-check dated facts before acting on them. Then it lists each store
with its name, absolute mount path, access, description, and an index line such as
`Index: _index.md, 587 entries, 127 KB (large: grep it, do not read it whole)`. Above 20 KB the
agent is told to search the index with Grep instead of reading it whole.
A `read_only` store gets the line "Do not write to this directory; changes reach it only
through dreaming."

The third part of a mount argument names a preload file. Its text is placed in the mount
note under **Instructions**, so every session starts with it without opening a file. The
usual choice is a short `_pinned.md` with rules that must never be missed. A missing preload
file is skipped without an error. The instructions are capped at 4,096 characters, as in
Managed Agents; longer text is cut and ends with `[... cut at 4,096 characters ...]`.
Keep `_pinned.md` short, because it costs context in every session.

To see the note exactly as an agent will see it, run:

```bash
dms mount-note --store team-wiki:read_only:/_pinned.md
```

## Steps

### Claude Code: install hooks and permissions with one command

`dms install --claude` writes everything the following hand-written blocks describe into a
Claude Code settings file: the `SessionStart` hook, the `Stop` hook for `read_write` mounts,
and the permission rules.

1. Look at the change first:

   ```bash
   dms install --claude --store team-wiki:read_only:/_pinned.md --dry-run
   ```

2. Write it:

   ```bash
   dms install --claude --store team-wiki:read_only:/_pinned.md
   ```

3. Check the setup:

   ```bash
   dms doctor
   ```

`--dry-run` prints the hook commands, the permission rules and, under `would_write`, the
whole settings file as it would look; it changes nothing. Without it, `dms install` writes
`~/.claude/settings.json`. With `--scope project` it writes `.claude/settings.json` in the
current directory, or in the directory given with `--project-dir`; `--settings FILE` names
any other file.

What it writes:

- A `SessionStart` hook that runs `dms hook claude-session-start` with all `--store`
  arguments.
- A `Stop` hook that runs `dms hook claude-commit` with the `read_write` stores, if there are
  any.
- The `additionalDirectories`, `allow` and `deny` rules that `dms hook claude-permissions`
  prints for the same stores.

The hook commands start with the absolute path of the `dms` you ran. If you started it as
`python3 -m dream_memory_store`, they start with the absolute path of that Python instead. A
data directory other than `~/.local/share/dream-memory-store` is passed with `--home`,
because hooks do not see your shell's `DMS_HOME`.

All other keys, hooks and rules in the file stay as they are. If the file existed, the old
version is copied to `settings.json.dms-backup-<UTC time>` next to it before the change.
`dms install` recognises its own entries: hook commands that run `dms` or
`dream_memory_store` with `hook claude-session-start` or `hook claude-commit`, and
permission entries that point into the data directory's `memory/` folder. A second run
replaces them, so list every store you want mounted each time. A run that changes nothing
writes nothing and makes no backup. To remove the entries again:

```bash
dms install --claude --uninstall
```

If a `read_write` store is protected, the output carries a warning with the
`dms store protect <store> --writable` command that lifts the protection.

The rest of this section shows the same settings written by hand, for when you want to
place the entries yourself.

### Claude Code by hand: add the mount note at session start

1. Print the hook output once to check that it works:

   ```bash
   dms hook claude-session-start --store team-wiki:read_only:/_pinned.md
   ```

   You see one line of JSON that starts with
   `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "Memory stores are mounted`.
2. Open the Claude Code settings file you want to use: `~/.claude/settings.json` for every
   project, or `.claude/settings.json` inside one project.
3. Add the command as a `SessionStart` hook under `hooks`:

   ```json
   {
     "hooks": {
       "SessionStart": [
         {
           "hooks": [
             {
               "type": "command",
               "command": "dms hook claude-session-start --store team-wiki:read_only:/_pinned.md"
             }
           ]
         }
       ]
     }
   }
   ```

4. Save the file.

A new Claude Code session now starts with the mount note in its context. The agent knows the
path but may still ask before reading it; the next block gives it read access.

### Claude Code by hand: allow reading and block writing

1. Generate the permission rules for the same mounts:

   ```bash
   dms hook claude-permissions --store team-wiki:read_only
   ```

   The output looks like this, with your own data directory in the paths:

   ```json
   {
    "permissions": {
     "additionalDirectories": [
      "/home/you/.local/share/dream-memory-store/memory/team-wiki"
     ],
     "allow": [
      "Read(//home/you/.local/share/dream-memory-store/memory/team-wiki/**)"
     ],
     "deny": [
      "Edit(//home/you/.local/share/dream-memory-store/memory/team-wiki/**)"
     ]
    }
   }
   ```

2. Merge the three lists into the `permissions` key of the same settings file. Keep any
   rules that are already there.
3. Save the file and start a new Claude Code session.

The `Read` rule also covers Glob and Grep, so the agent can search the store without asking.
The double slash marks an absolute path in Claude Code permission rules. A `read_only` mount
gets one `Edit` deny rule, which Claude Code applies to every file-editing tool (a `Write`
deny rule would not be matched by its file permission checks); a `read_write` mount gets none
and no write rule either, so writes into it follow your usual edit permissions.

### Claude Code by hand: record what a session writes

Use this block only for `read_write` mounts.

1. Change the access in the `SessionStart` hook to `team-wiki:read_write`, and regenerate
   the permission rules with `dms hook claude-permissions --store team-wiki:read_write`.
2. Add a `Stop` hook that runs `claude-commit` for the same mounts. A complete settings file
   then looks like this:

   ```json
   {
     "permissions": {
       "additionalDirectories": [
         "/home/you/.local/share/dream-memory-store/memory/team-wiki"
       ],
       "allow": [
         "Read(//home/you/.local/share/dream-memory-store/memory/team-wiki/**)"
       ],
       "deny": []
     },
     "hooks": {
       "SessionStart": [
         {
           "hooks": [
             {
               "type": "command",
               "command": "dms hook claude-session-start --store team-wiki:read_write:/_pinned.md"
             }
           ]
         }
       ],
       "Stop": [
         {
           "hooks": [
             {
               "type": "command",
               "command": "dms hook claude-commit --store team-wiki:read_write"
             }
           ]
         }
       ]
     }
   }
   ```

3. Make sure the store's directory is writable:

   ```bash
   dms store protect team-wiki --writable
   ```

   The output ends with `"protected": false`.

Claude Code passes the session id to the hook on standard input. `claude-commit` records
every file the session created, changed, moved or deleted as versions with the actor
`session:<session id>`, and makes one git commit per store. `read_only` mounts in the same
command are skipped. When nothing changed, nothing is committed. `Stop` runs after each
answer, so a long session produces one commit per answer that wrote something. If you prefer
one commit at the end, register the same command under `SessionEnd` instead, or under both.

A dream, including the nightly one, leaves a writable store writable, so a `read_write`
mount keeps working after it.

### One set of hooks for every project: routes

A user-wide hook serves every project, but a project usually needs its own stores. Put the
choice into `DMS_HOME/mounts.json` and install the hooks with `--routes`; at session start the
hook reads the session's working directory and mounts the stores of the matching route.

1. Write `mounts.json` in your data directory:

   ```json
   {
     "default": ["general:read_only"],
     "routes": [
       {"project": "Claude/team-app",
        "stores": ["team-wiki:read_write:/_pinned.md", "general"]}
     ]
   }
   ```

   `project` matches when it appears in the working directory as whole path segments:
   `Claude/team-app` matches `/home/you/Claude/team-app/src` but not
   `/home/you/Claude/team-app-old`. When several routes match, the longest `project` wins.
   A directory no route matches gets `default`; leave `default` empty to mount nothing there.
2. Check what a directory gets:

   ```bash
   dms routes --cwd ~/Claude/team-app
   dms mount-note --cwd ~/Claude/team-app
   ```

3. Install the hooks without `--store`:

   ```bash
   dms install --claude --routes
   ```

The hook commands now carry no store list, so a change to `mounts.json` takes effect in the
next session. For Claude Code the permission rules are written at install time for every
store the routes name, `read_write` if any route writes to it, so run `dms install --claude
--routes` again after you add a store to the file. `dms doctor` checks that the file parses
and that every store in it exists. If the file is broken, the hook does not fail: the session
starts with a one-line warning instead of the mount note.

### Codex: the same hooks in hooks.json

Codex reads hooks from `~/.codex/hooks.json` in the same layout as Claude Code and accepts the
same `additionalContext` output, so the mount note reaches every Codex session too.

1. Write the hooks:

   ```bash
   dms install --codex --routes
   ```

   or with fixed stores, `dms install --codex --store team-wiki:read_only`. The `SessionStart`
   hook runs `dms hook session-start --client codex`, and for `read_write` mounts a `Stop`
   hook runs `dms hook commit --client codex`.
2. Trust the new hooks: add `--trust` to the install command, or start `codex` once in a
   terminal and approve them when it asks. Codex runs only hooks it has trusted; an
   untrusted hook is skipped without a message in non-interactive runs. `dms doctor` shows
   the state in its `codex hooks` line.
3. Protect every store that is meant to be read-only, because Codex has no deny rules:

   ```bash
   dms store protect team-wiki
   ```

   `dms install` warns about each `read_only` store that is still writable.

### Antigravity: an entry in ~/.gemini/config/hooks.json

Antigravity (`agy`) reads its hooks from `~/.gemini/config/hooks.json`, one named entry per
tool. Its payloads are camelCase, and a hook adds text to the session through `injectSteps`.

1. Write the entry:

   ```bash
   dms install --agy --routes
   ```

   It adds an entry `dream-memory-store` with a `SessionStart` hook
   (`dms hook session-start --client agy`), which takes the project from `workspacePaths`, and
   for `read_write` mounts a `Stop` hook (`dms hook commit --client agy`), which records the
   writes under the session's `conversationId`. Other entries in the file stay as they are.
2. Protect the read-only stores as for Codex.

`dms install --agy --uninstall` removes only the `dream-memory-store` entry.

### Agents without hooks: put the note in the instruction file

An agent that runs no hooks can still read the stores if its instruction file names them.

1. Change to the project directory whose `AGENTS.md` the agent reads.
2. Append the note:

   ```bash
   dms mount-note --store team-wiki:read_only:/_pinned.md >> AGENTS.md
   ```

3. Protect `read_only` stores with `dms store protect <store>`, and after a session with a
   `read_write` mount record what the agent wrote with `dms store sync <store> --actor <name>`.

The text in `AGENTS.md` is a copy. Repeat step 2 (after removing the old note) when you
change `_pinned.md`, the store description, or the data directory.

## Check that it worked

- In Claude Code, start a new session and ask "Which memory stores do you have?" The answer
  names `team-wiki` and its path. Ask a question the store answers; the agent reads
  `_index.md` and then the linked files.
- In Codex, start `codex` in a terminal, trust the hooks if it asks, and ask the same
  question. If it knows no store, run `dms install --codex --dry-run` with the same options:
  `changed: false` means the hooks are in place, so look at trust and routes next.
- In Antigravity, start a new conversation in the project's workspace and ask the same
  question. `~/.gemini/config/hooks.json` holds the entry `dream-memory-store` with
  `"enabled": true`.
- With routes, `dms routes --cwd <project directory>` lists the stores the session should
  name.
- With a `read_only` mount, ask the agent to add a line to a file in the store. Claude Code
  refuses because of the deny rule.
- With a `read_write` mount, let the agent write one file, wait for its answer to finish,
  then run `dms store log team-wiki --limit 1`. The newest entry has the actor
  `session:<id>`.

If the session starts without the note, or writes are refused where you expected them to
work, see [Troubleshooting](10-troubleshooting.md). History and rollback of what sessions
wrote are covered in [History, rollback and redaction](07-history-and-recovery.md).
