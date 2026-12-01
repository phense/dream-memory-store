---
id: C-090
title: Migrating from agentic-rag
type: task
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-040, C-050]
assets: []
last_reviewed: unreviewed
summary: Move the knowledge of an agentic-rag installation into one memory store per domain with a resumable script, then compare both systems on your own questions.
---

# Migrating from agentic-rag

## Goal

Each domain of your [agentic-rag](https://github.com/phense/agentic-rag) knowledge base
becomes a memory store of the same name, built by dreams over the exported entries, with the
pinned rules in `_pinned.md`. Afterwards you can measure on your own questions how the two
systems answer.

The migration does not copy entries one to one. It turns the exported entries into input
sessions and lets dreams write a store from them, the same way a dream learns from
transcripts: duplicates are merged, contradictions are marked, and the result is a set of
linked Markdown files with an `_index.md`.

## Before you start

- Dream-Memory-Store installed from a clone of the repository, because the migration and
  comparison scripts live in `scripts/`. `dms` works, and `claude -p "say ok"` answers (see
  [Quick start](03-quick-start.md)).
- Read access to the agentic-rag database, to export its documents and pins.
- Optional: the local uploader's `spool.sqlite`, if transcript windows were never uploaded.
- Time and money. One measured run: about $0.30 at list price per input package of about
  48 KB with Sonnet. Packages are 48 KB by default, so a domain with 4.8 MB of active entries
  becomes about 100 packages and costs roughly $30 at list price. On a subscription the
  tokens count against your plan instead (see
  [Privacy, cost and agent isolation](08-privacy-cost-and-isolation.md)).
- Enough disk space for `DMS_HOME`: every dream copies its inputs to `records/` while it
  runs and keeps one log per agent there afterwards.

The scripts read `DMS_HOME` from the environment. Export it before you start if you do not
use the default `~/.local/share/dream-memory-store`.

## Steps

### Export from agentic-rag

1. Export the active documents as JSON Lines, one object per line. The adapter reads these
   fields: `domain`, `slug`, `title`, `body`, `dtype`, `status`, `created_at`, `updated_at`,
   `verified_at` and `project_scope`. Entries whose `status` is not `active` are skipped; an
   entry without `domain` goes to `general`. With PostgreSQL, for example:

   ```bash
   psql "<connection>" -At -o documents.jsonl -c "select row_to_json(d) from (select domain, slug, title, body, dtype, status, created_at, updated_at, verified_at, project_scope from documents where status = 'active') d"
   ```

   `-At` prints each row as it is, one JSON object per line. Do not use `\copy ... to` for this:
   the COPY text format escapes backslashes, so every `\n` or `\"` inside the JSON becomes
   `\\n` or `\\"` and the file no longer parses. Check the result with
   `python3 -c "import json,sys; [json.loads(l) for l in open(sys.argv[1])]" documents.jsonl`.

2. Export the pinned rules as JSON Lines as well, one object per pin with the rule text in
   `body`. Save them as `pins.jsonl`. In agentic-rag the `pins` table usually holds only a
   reference such as `[[slug]] — slug`; the rule text is the body of the pinned document. Join
   the two, for example:

   ```bash
   psql "<connection>" -At -o pins.jsonl -c "select json_build_object('body', d.title || ': ' || d.body) from pins p join documents d on d.id = p.document_id where p.active"
   ```

   The script writes one bullet per pin into `_pinned.md`, and a mount preloads at most 4,096
   characters of it. Long pinned documents exceed that quickly, so shorten the bodies to one
   rule each, or write `_pinned.md` by hand and leave out `--pins`.
3. Copy the uploader's `spool.sqlite`, if you want the transcript windows that never reached
   the server. The adapter opens it read-only.

You now have `documents.jsonl`, optionally `pins.jsonl`, and optionally `spool.sqlite`.

### Create the stores and import the inputs

1. Create one store per domain, named exactly like the domain, because the script finds the
   store by the domain name:

   ```bash
   dms store create general --description "General knowledge from agentic-rag"
   dms store create ops --description "Operations knowledge from agentic-rag"
   ```

2. Import the documents:

   ```bash
   dms session import agentic-rag-docs "documents.jsonl?chunk_kb=48"
   ```

   The `agentic-rag-docs` source groups the entries of each domain in creation order into
   note files of about `chunk_kb` kilobytes (default 48). Each note file becomes one session
   and is one input for a dream. Add `domain=<name>` to the query, as in
   `"documents.jsonl?domain=ops&chunk_kb=48"`, to import a single domain.
3. Import the spool, if you have one:

   ```bash
   dms session import agentic-rag-spool spool.sqlite
   ```

   Windows that were never uploaded (pending, blocked or failed) are grouped into one
   session per original session, with compaction handoffs added as events.
4. Check what arrived:

   ```bash
   dms session list --source agentic-rag-docs
   ```

You see one entry per note file, with titles such as
`agentic-rag ops documents 3 (27 entries)`.

### Try one small domain first

1. Pick the smallest domain and run the migration for it alone:

   ```bash
   python3 scripts/migrate_agentic_rag.py --domains ops
   ```

   The script dreams over the domain's inputs in place, oldest first, as a chain of dreams
   of at most 100 inputs each (the same `Dreams.create_chain` that `dms dream create` uses). It prints each dream's status, its list-price cost, the number of agents and
   the permission denials.
2. Look at the result:

   ```bash
   dms memory get ops --path /_index.md
   dms store log ops --limit 5
   ```

3. Mount the store in one Claude Code session (see
   [Giving your agents the memory](06-mounting-memory.md)) and ask a few questions you know
   the answer to.

If the answers are good and the cost per input matches your estimate, continue. If not,
adjust the options in the table below and run the small domain again in a fresh store
(`dms store delete ops --yes`, then `dms store create ops`). The imported sessions stay.

| Option | Default | Effect |
|---|---|---|
| `--domains` | required | comma-separated domains; each needs a store of the same name |
| `--with-spool` | none | domains that also take all spool sessions |
| `--pins` | none | JSON Lines file of pins |
| `--pins-store` | `general` | the domain whose store gets `_pinned.md`; it must be among `--domains` |
| `--instructions-file` | built-in text | dream instructions; the built-in text asks to keep each entry's dates, treat later entries as possible corrections, write in the language of the sources, and leave `_pinned.md` unchanged |
| `--model` | `sonnet` | model for analyzers and organizer |
| `--group-size` | `8` | analyzers per group |
| `--parallel` | `3` | analyzers running at once |
| `--organize-every` | `40` | scoped organizer pass after this many changed memories |

These defaults come from the measured run: group size 8, a scoped organizer every 40 changed
memories, three analyzers at a time. It ran on a small cloud machine with 8 GB of memory, as
three script runs in parallel, each over its own list of domains; with nine agents running at
the same time the load stayed around 0.6. The whole migration took more than one 5-hour usage
window of a Claude subscription; dreams wait for the reset (see
[Running dreams](05-running-dreams.md)), so plan the run for hours you do not need Claude
yourself.

### Migrate all domains

1. Run the script for the remaining domains, with pins and spool where they belong:

   ```bash
   python3 scripts/migrate_agentic_rag.py --domains general,ops \
       --with-spool general --pins pins.jsonl --pins-store general
   ```

   For the pins store, the script first writes `/_pinned.md`: a heading line and one bullet
   per pin. If `_pinned.md` already exists, it is left as is.
2. Wait for the last line. `ALL DONE` means every dream completed; `STOPPED WITH FAILURES`
   means at least one dream failed, and the script exits with status 1.
3. After a failure, fix the cause (see [Troubleshooting](10-troubleshooting.md)) and run the
   same command again. Inputs that a dream of the same store already analyzed are skipped,
   also those from a failed or canceled dream, so the rerun continues where the failure
   happened.

In one domain the script stops at the first failed dream, cancels the dreams of the chain
that have not run yet, and moves on to the next domain.
To decide what is already done it calls `Dreams.analyzed_sessions`, the same rule
`dms dream resume` uses: every input of a completed dream of the store counts, and of a
failed or canceled one the inputs of the analyzer groups it finished, minus the inputs listed
in `report.failures`.

### Compare the two systems

`dms eval` asks the same questions to both systems and lets a judge score the answers. For
each question and run, one isolated Sonnet agent answers with only the agentic-rag MCP server
(read-only: `memory_search`, `memory_get`, `memory_neighbors`), and another one with only the
store directories (Read, Glob, Grep). A Sonnet judge counts how many of the question's key
facts each answer states. [Measure whether the memory improves](05-running-dreams.md#measure-whether-the-memory-improves)
describes the command in full; this section adds the `rag` side.

1. Write a questions file. Each entry has `id`, `domain`, `question` and `facts`; the
   domain names both the agentic-rag domain and the store. Start from
   `scripts/eval/questions.example.json`.
2. Run the comparison:

   ```bash
   dms eval --questions my-questions.json --systems dms,rag \
       --mcp-python <python with agentic_rag> --runs 2 --out results.json
   ```

   `--mcp-python` is a Python interpreter that can import `agentic_rag`. Use
   `--store-map ops=ops-wiki` when a store is named differently from its domain. If a store
   named `general` exists, it is mounted next to the domain's store.
   `python3 scripts/eval/compare.py` with the same options does the same from a checkout
   without installing `dms`.
3. Read the summary printed at the end. Per system it shows `mean_score` (share of key facts
   stated), `contradictions`, `mean_cost_usd`, `mean_input_tokens`, `mean_seconds`,
   `mean_turns` and `not_found`. `results.json` holds every answer and grade.

The answer prompt asks for an answer in the question's language and the phrase `not found`
when the memory has no answer; `not_found` counts that phrase (and its German form
`nicht gefunden`). `--persona` sets the first sentence of both answer prompts, for example
your team's role.

A first small comparison on one domain, 6 questions with 2 runs each, Sonnet answering and
Sonnet judging, gave these results. The sample is small, so treat them as preliminary; a
full comparison is pending.

| | Dream-Memory-Store | agentic-rag |
|---|---|---|
| Score (share of key facts) | 0.83 | 0.60 |
| Cost per question, list price | $0.044 | $0.078 |
| Input tokens per question | about 20k | about 70k |
| Time per question | about 10 s | about 25 s |
| "Not found" answers | 2 of 12 | 5 of 12 |

### Switch your agents over

When the comparison satisfies you, replace agentic-rag in the agents' configuration. Do it
per agent, and keep the agentic-rag database until you are sure you will not go back.

1. Write `DMS_HOME/mounts.json` with one route per project, mounting the store that used to
   be the project's domain (see
   [Giving your agents the memory](06-mounting-memory.md#one-set-of-hooks-for-every-project-routes)).
   Give the store with the former pins its `_pinned.md` as preload.
2. Remove the agentic-rag hooks and MCP servers: in Claude Code the hooks that run
   `agentic_rag.hooks.*` in `~/.claude/settings.json` and the servers in `~/.claude.json`;
   in Codex the same hooks in `~/.codex/hooks.json` and the `[mcp_servers.agentic-rag*]`
   tables in `~/.codex/config.toml`; in Antigravity the `agentic-rag` entry in
   `~/.gemini/config/hooks.json` and the servers in `~/.gemini/config/mcp_config.json`.
3. Install the store hooks for each agent:

   ```bash
   dms install --claude --routes
   dms install --codex --routes
   dms install --agy --routes
   ```

4. Replace instructions that tell agents to call `memory_search` or `memory_save` with the
   mount note's way of working: read the store, and write into a `read_write` store.
5. Import the new sessions every night with `dms nightly`. Antigravity sessions carry no
   project path, so a run with `--project` skips them. If you use Antigravity, add a second
   run without `--project` and with its own state file, for example
   `dms nightly --store <store> --source agy --state agy` (see
   [Running dreams](05-running-dreams.md#dream-every-night)).

## Check that it worked

- `dms dream list --limit 20` shows the migration dreams as `completed`.
- Each store has an `_index.md` that lists its files, and `dms store log <domain>` shows
  commits from analyzer groups and organizer passes, with a `dream/<id>` tag at the top.
- The pins store has `/_pinned.md`. Mount it with `:read_only:/_pinned.md` so every session
  starts with the rules.
- Your sessions answer questions from the stores as well as or better than they did with
  agentic-rag, measured with `dms eval --systems dms,rag` on your own questions.

When everything is in place, point your agents' mounts at the new stores and keep importing
new sessions with `dms nightly`, as described in [Running dreams](05-running-dreams.md).
