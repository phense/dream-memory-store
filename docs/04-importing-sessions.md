---
id: C-040
title: Importing sessions from your agents
type: task
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-030]
assets: []
last_reviewed: unreviewed
summary: Import transcripts from Claude Code, Codex, Antigravity, ChatGPT and claude.ai exports and plain notes, then pick the session ids a dream should read.
---

# Importing sessions from your agents

## Goal

You import the transcripts a dream should learn from and end up with a file of session ids
to pass to `dms dream create`.

## Before you start

- `dms` is installed; see [Quick start](03-quick-start.md).
- You know which source each transcript comes from. `dms session sources` prints the list.

| Source | What it reads | Where it looks |
|---|---|---|
| `claude-code` | Claude Code sessions | finds them in `~/.claude/projects/*/*.jsonl` |
| `codex` | OpenAI Codex CLI sessions | finds them in `~/.codex/sessions/**/rollout-*.jsonl` |
| `agy` | Google Antigravity CLI sessions | finds them in `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript_full.jsonl` |
| `chatgpt` | ChatGPT data export | the path you give: `conversations.json` or the export `.zip` |
| `claude-ai` | claude.ai data export | the path you give: `conversations.json` or the export `.zip` |
| `text` | notes and log files, one file per session | the files or directories you give (`.md`, `.markdown`, `.txt`, `.log`) |
| `agentic-rag-spool` | agentic-rag transcript windows not yet uploaded | the path to `spool.sqlite` you give |
| `agentic-rag-docs` | agentic-rag documents exported as JSONL | the path you give; see [Migrating from agentic-rag](09-migrating-from-agentic-rag.md) |

The first three sources find their files on their own. The others need the path to the file
or directory on the command line.

Two filters behave differently from what you might expect:

- `--since` works only for the three sources that find their own files. It compares the
  file's modification time. It accepts a number with `m` (minutes), `h` (hours) or `d`
  (days), such as `24h` or `7d`, or an ISO time such as `2026-11-01T00:00:00Z`.
- `--project` keeps only sessions whose project path contains the text you give. Claude
  Code, Codex and the agentic-rag spool record a project path. Antigravity sessions, exports
  and notes have none, so `--project` skips all of them.

## Steps

### Import from Claude Code, Codex or Antigravity

1. Import the Claude Code sessions changed in the last seven days in one project:

   ```bash
   dms session import claude-code --since 7d --project my-app
   ```

2. Import the Codex sessions from the same period and project:

   ```bash
   dms session import codex --since 7d --project my-app
   ```

3. Import the Antigravity sessions, without `--project`:

   ```bash
   dms session import agy --since 7d
   ```

Each command prints counts and the ids of new or changed sessions:

```json
{
 "counts": {"created": 5, "updated": 1, "unchanged": 9, "skipped": 2, "failed": 0},
 "sessions": ["sesn_01...", "..."],
 "errors": []
}
```

`unchanged` sessions were imported before and have not changed; they keep their id and are
not listed under `sessions`. `skipped` sessions did not match `--project`. A file that
cannot be read counts as `failed` and appears under `errors`; the import continues with the
next file.

### Import a ChatGPT or claude.ai export

1. Request the data export in ChatGPT or claude.ai and download the `.zip` file.
2. Import it as a whole:

   ```bash
   dms session import chatgpt ~/Downloads/chatgpt-export.zip
   ```

3. For a claude.ai export, use the `claude-ai` source the same way:

   ```bash
   dms session import claude-ai ~/Downloads/claude-export.zip
   ```

Each conversation in the export becomes one session, titled as in the export. Importing a
newer export of the same account updates the conversations that changed and leaves the rest
`unchanged`.

### Import notes and log files

1. Put the notes that belong to one topic into files, one session per file, for example
   `notes/deploy.md`.
2. Import a single file or a whole directory:

   ```bash
   dms session import text notes/
   ```

3. Check that every file arrived:

   ```bash
   dms session list --source text
   ```

Each `.md`, `.markdown`, `.txt` or `.log` file in the directory and its subdirectories
becomes one session titled with the file name. The dream is told that such a file holds
notes, not a recorded agent session. Re-importing the same path updates the session when the
file changed.

### Choose the sessions for a dream

1. List what the registry holds, oldest first:

   ```bash
   dms session list --source claude-code
   ```

2. Read a session the way the dream will read it:

   ```bash
   dms session show sesn_01...
   ```

3. Write the ids you want into a file, one per line. For example, the 20 newest Claude Code
   sessions from projects whose path contains `my-app`:

   ```bash
   dms session list --source claude-code --project my-app --ids | tail -n 20 > ids.txt
   ```

4. Count the lines. A dream takes 1 to 100 sessions; with more, `dms dream create` runs a
   chain of dreams (see [Running dreams](05-running-dreams.md#dream-over-more-than-100-sessions)):

   ```bash
   wc -l ids.txt
   ```

`dms session list` prints `id`, `source`, `title`, `project`, `created_at` and `size` (in
bytes) for each session. Its `--project` matches any part of the project path, as in
`dms session import`; `*` stands for any text in between. Its `--since` filters by the time of the import, not
the time of the session. `dms session show` also accepts the source's own session id, for
example a Claude Code session UUID.

## What the import does to a transcript

Each session is written once, as plain text, to `<DMS_HOME>/sessions/<session-id>.txt`,
readable only by you. `DMS_HOME` is `~/.local/share/dream-memory-store` unless you set the
environment variable or pass `--home`. While writing, the import:

- shortens tool results longer than 3,000 characters, tool call inputs longer than 2,000
  and messages longer than 12,000 to their first 70 % and last 30 %, with a line saying how
  many characters were left out;
- replaces values that look like credentials with `[REDACTED]`: private keys, `sk-` and
  GitHub tokens, Slack tokens, AWS access key ids, JSON web tokens, and values after words
  such as `password`, `secret`, `token` or `api_key`;
- drops text the agent tool injected itself, such as Claude Code's `<system-reminder>`
  blocks.

The masking catches common formats only. Before you dream over sessions that handled
secrets, read [Privacy, cost and agent isolation](08-privacy-cost-and-isolation.md).

## Check that it worked

- `wc -l ids.txt` prints a number of 1 or more; above 100 the ids become a chain of dreams.
- `dms session show <id>` for one of the ids prints a `SESSION` line followed by `USER:` and
  `AGENT:` blocks, or your note text for a `text` session.

If an import prints `"created": 0` and `"skipped"` above 0, your `--project` text does not
occur in the sessions' project paths; run the import without `--project` and look at the
`project` column of `dms session list`. If it prints `"failed"`, the `errors` list names the
file and the reason. More cases are in [Troubleshooting](10-troubleshooting.md).

Next: [Running dreams](05-running-dreams.md).
