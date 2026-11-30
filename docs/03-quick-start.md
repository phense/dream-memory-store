---
id: C-030
title: "Quick start: your first dream"
type: tutorial
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-020]
assets: []
last_reviewed: unreviewed
summary: Install Dream-Memory-Store, import three Claude Code sessions, dream over them into a new store, read the result and give it to Claude Code.
---

# Quick start: your first dream

## What you will build

At the end of this tutorial you have:

- a memory store called `team-wiki`,
- three of your recent Claude Code sessions imported,
- a completed dream that turned those sessions into a new store with linked Markdown files
  and an `_index.md`,
- a Claude Code setup that shows the new store to every session it starts.

The tutorial uses Claude Code sessions because they are found automatically. Codex,
Antigravity and the other sources work the same way; see
[Importing sessions](04-importing-sessions.md).

## Before you start

- **Shell and Python.** A Linux or macOS shell with Python 3.11 or later
  (`python3 --version`) and git (`git --version`). Without git the store still works, but
  you get no git history and a warning on each change.
- **Claude Code, logged in.** The `claude` command must be on your `PATH` and logged in to
  your Claude account. The dreaming agents use that login; you do not need an API key.
- **A few Claude Code sessions** from the last week, in a project directory whose path you
  know, for example `~/src/my-app`.
- **Time and usage.** The dream itself takes minutes. It counts against your Claude plan
  usage like any other Claude Code work. As a point of comparison, a dream over the
  cookbook's 11 example transcripts took about 76 seconds and about $1.34 at list price.

## Step 1: Install `dms`

1. Clone the repository and change into it:

   ```bash
   git clone https://github.com/phense/dream-memory-store.git
   cd dream-memory-store
   ```

2. Create a virtual environment and activate it:

   ```bash
   python3 -m venv .venv
   . .venv/bin/activate
   ```

3. Install the package in editable mode:

   ```bash
   pip install -e .
   ```

4. Check that the command works:

   ```bash
   dms --help
   ```

5. Check the machine:

   ```bash
   dms doctor
   ```

6. Check that Claude Code answers with the model the dreaming agents use:

   ```bash
   claude -p --model sonnet "Reply with the word ready."
   ```

`dms --help` lists the commands `store`, `git`, `memory`, `version`, `session`, `dream`,
`mount-note`, `hook`, `install`, `doctor`, `search` and `nightly`. `dms doctor` prints one
line per check, each starting with `ok`, `warn` or `fail`; the lines for `claude`, `login`
and `home` must say `ok`. A `fail` line is followed by a `fix:` line that names the next
step. Claude replies `ready`. If Claude asks you to log in instead, run `claude` once, log
in, and repeat the step.

## Step 2: Create the store and import sessions

1. Create the store:

   ```bash
   dms store create team-wiki --description "What our agents learned"
   ```

2. Import the Claude Code sessions of the last seven days from your project. Replace
   `my-app` with a part of your project directory's path:

   ```bash
   dms session import claude-code --since 7d --project my-app
   ```

3. Write the ids of the three newest sessions from that project to a file:

   ```bash
   dms session list --source claude-code --project my-app --ids | tail -n 3 > ids.txt
   ```

4. Look at one of them to see what the dream will read:

   ```bash
   dms session show "$(head -n 1 ids.txt)" | head -n 40
   ```

`dms store create` prints the new store as JSON, with `"slug": "team-wiki"` and a
`mount_path` ending in `memory/team-wiki`. The import prints counts such as
`"created": 12` and the new session ids. `ids.txt` holds three lines that start with
`sesn_`. `dms session show` starts with a `SESSION` line, followed by `USER:`, `AGENT:`,
`TOOL CALL` and `TOOL RESULT` blocks.

If the import reports `"created": 0`, check the `--project` value: it must be part of the
directory path in which you ran Claude Code.

## Step 3: Run the dream

1. Start the dream and wait for it to finish:

   ```bash
   dms dream create --store team-wiki --sessions-file ids.txt --wait
   ```

2. Watch the progress lines while it runs. They look like this:

   ```text
   [drm_01...] group 1/1: 3 analyzers
   [drm_01...] organizer
   ```

3. When the JSON result appears, find `"status"` and the `memory_store_id` under
   `"outputs"`. Copy that id; this tutorial calls it `<output-store>`.

The result ends like this, shortened:

```json
"status": "completed",
"outputs": [{"type": "memory_store", "memory_store_id": "memstore_01..."}],
"usage": {..., "cost_usd_list_price": ..., "agents": 4, "permission_denials": 0},
"report": {"inputs_expected": 3, "inputs_processed": 3, "organized": true, ...},
"error": null
```

`cost_usd_list_price` depends on your sessions. Three analyzers and one organizer make
`"agents": 4`.
`team-wiki` itself is unchanged: the dream wrote into a new store named
`team-wiki dream <date> <suffix>`.

If the status is `failed`, the `error` field says why. See
[Troubleshooting](10-troubleshooting.md).

## Step 4: Read what the dream wrote

1. Show the output store and note its `mount_path`:

   ```bash
   dms store get <output-store>
   ```

2. Read the table of contents:

   ```bash
   cat <mount_path>/_index.md
   ```

3. List the memory files the index links to:

   ```bash
   ls -R <mount_path>
   ```

4. Show the store's history:

   ```bash
   dms store log <output-store> --limit 5
   ```

`_index.md` lists one line per memory, `[[slug]]` and a sentence, under `## <topic>`
headings. Each memory starts with a frontmatter block (`name`, `description`). The log is a
JSON list of commits. One has the `actor` `<dream-id>:analyzers:group1`, one
`<dream-id>:organizer:final`, and the `refs` of the newest commit contain
`tag: dream/<dream-id>`.

## Step 5: Give the store to Claude Code

1. Print the mount note that your sessions will receive:

   ```bash
   dms mount-note --store <output-store>:read_only
   ```

2. Preview what `dms install` would change in your Claude Code settings:

   ```bash
   dms install --claude --store <output-store>:read_only --dry-run
   ```

3. Write the change:

   ```bash
   dms install --claude --store <output-store>:read_only
   ```

4. Run the checks again:

   ```bash
   dms doctor
   ```

5. Start a new Claude Code session and ask it: "Which memory stores are mounted, and what
   does the index say?"

The mount note begins with "Memory stores are mounted for this session as directories" and
lists the store with its path and `(read-only)`. The dry run prints JSON with
`"changed": true`, the `SessionStart` hook command under `hooks`, the permission rules under
`permissions`, and under `would_write` the whole settings file as it would look afterwards.
The real run writes `~/.claude/settings.json` and keeps everything else in it. If the file
existed, the output names a backup copy next to it, `settings.json.dms-backup-<time>`.

The hook command starts with the absolute path of the `dms` you ran, so it works although
Claude Code runs hooks outside your virtual environment. In the new session, Claude names
the store and summarizes `_index.md`.

## What you have learned

You imported sessions, ran a dream that wrote a new store without touching its input, read
the result and its history, and mounted it read-only in Claude Code.

Next:

- [Importing sessions](04-importing-sessions.md) for Codex, Antigravity, exports and notes.
- [Running dreams](05-running-dreams.md) for larger dreams, dreaming in place and the
  nightly run.
- [Giving your agents the memory](06-mounting-memory.md) for Codex, Antigravity and
  `read_write` mounts.
