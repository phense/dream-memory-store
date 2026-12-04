---
id: C-050
title: Running dreams
type: task
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-040]
assets: [A-002]
last_reviewed: unreviewed
summary: Start, follow, review and clean up a dream; resume a failed one; steer it with instructions and standing store rules; feed a store through its inbox, including removal and correction notes; size it for many sessions; dream in place and undo it; prune old dream records; run it every night from cron; and measure with dms eval whether the memory answers better.
---

# Running dreams

## Goal

You run a dream over a set of sessions, check that every session was analyzed, and either
put the improved store to use or discard it. The later sections show how to steer a dream,
size it for many sessions, update a store in place, and repeat the whole thing every night.

## Before you start

- **A store and session ids.** The store exists (`dms store list`) and is not archived, and
  you have a file with session ids, one per line. One dream takes 1 to 100 sessions; more are
  split into a chain of dreams, see [Dream over more than 100 sessions](#dream-over-more-than-100-sessions).
  See [Importing sessions](04-importing-sessions.md).
- **A working Claude Code login.** The dreaming agents run as `claude -p --model sonnet`
  with your local login. On a machine without an interactive login, such as a server or a
  cron job, create a long-lived token with `claude setup-token` and save it in
  `~/.config/dream-memory-store/claude-oauth-token` (or in the file named by
  `DMS_CLAUDE_TOKEN_FILE`). If `claude` is not on your `PATH`, set `DMS_CLAUDE_BIN` to its
  full path.
- **No API key by accident.** `ANTHROPIC_API_KEY` is removed from the agents' environment,
  so a dream uses your subscription even when the key is set in your shell. To bill a dream
  to the API key instead, set `DMS_USE_API_KEY=1`.
- **A sense of the cost.** Each session is read in full by its own analyzer, so cost grows
  with the number and length of sessions. A dream over the cookbook's 11 example
  transcripts completed in about 76 seconds, analyzed 11 of 11, had 0 permission denials
  and cost about $1.34 at list price. All agents here run on Sonnet. The cookbook runs its
  analyzers and organizer on Haiku by default and reports $0.36 for the same files. The cost
  figures are Claude Code's list-price estimate. On a subscription they
  count against your plan usage and are not billed per token.

## What a dream does

Python code runs the steps below in the same order every time. Only the analyzers and the
organizer are Claude agents. They get the file tools Read, Write, Edit, Glob and Grep, may
write only inside the output store, and may read only the store and their copies of the
sessions.

```mermaid
sequenceDiagram
    participant D as dms
    participant S as Output store
    participant A as Analyzers
    participant O as Organizer
    participant G as Git history
    D->>S: Clone the input store, or tag its history pre-dream/ID with --in-place
    D->>D: Copy the sessions read-only into the dream's records
    loop Each group of --group-size sessions
        D->>A: Start up to --parallel analyzers, one per session
        A->>S: Read, correct and add memories
        D->>G: Record versions and commit (analyzers:groupN)
        opt Changed memories since the last pass reach --organize-every
            D->>O: Scoped pass over the changed files
            O->>S: Merge, relink, update _index.md
            D->>G: Commit (organizer:scopedN)
        end
    end
    D->>O: Final pass over the whole store
    O->>S: Merge, relink, mark conflicts, rebuild _index.md
    D->>G: Commit (organizer:final)
    D->>S: Remove "MOVED TO" stub files
    D->>G: Commit (stub-sweep)
    D->>S: Restore the store's earlier protection
    D->>G: Tag dream/ID if the dream completed
```

*Alt text: A dream runs analyzer groups, commits after each, organizes, then tags the
result.*

The organizer cannot delete files. When it merges or renames a memory, it leaves a stub
file that contains only `MOVED TO [[new-slug]]`; the stub sweep at the end removes those.

A dream moves through the states `pending`, `running`, and then `completed`, `failed` or
`canceled`, as in the hosted
[Dreams API](https://platform.claude.com/docs/en/managed-agents/dreams). It completes only
when every session was analyzed and the final organizer pass finished. A failed or canceled
dream keeps everything written up to that point.

## Steps

### Start the dream

1. Decide where the result goes. By default the dream writes a new store and leaves
   `team-wiki` unchanged. To update `team-wiki` itself, add `--in-place`; see
   [Dream in place](#dream-in-place).
2. Start the dream in the background:

   ```bash
   dms dream create --store team-wiki --sessions-file ids.txt --detach
   ```

3. Copy the `id` (`drm_01...`) and the `log` path from the JSON it prints.

The dream is now running in its own process, and its progress goes to the log file
`<DMS_HOME>/records/<dream-id>.log`. Instead of `--detach` you can pass `--wait`, which runs
the dream in your terminal, prints the finished dream and exits with status 1 unless the
dream completed. With neither option the dream is only created, with status `pending`; start
it later with `dms dream run <dream-id>`, which exits the same way as `--wait`.

You can also pass session ids directly with `--sessions sesn_01...,sesn_01...`. Both options
can be combined.

### Follow it

1. Show the dream's current state:

   ```bash
   dms dream get <dream-id>
   ```

2. Watch the progress lines:

   ```bash
   tail -f <log>
   ```

3. To stop the dream early, cancel it:

   ```bash
   dms dream cancel <dream-id>
   ```

`dms dream get` shows `status`, the `usage` so far and a `report` with one entry per
finished group under `groups`. The log shows a line such as
`[drm_01...] group 2/5: 20 analyzers` per group and `[drm_01...] organizer` for the final
pass. A canceled dream stops its agents and reports `"status": "canceled"`; the output store
keeps what was written up to then.

If an agent runs into a usage limit of your Claude plan, the dream does not fail. The log
shows `usage limit reached; waiting N min` with Claude's own message, the dream waits until
the reset time named in that message plus two minutes, and then runs the same agent again.
The dream stays `running` meanwhile and can still be canceled. A wait longer than six hours,
or more than three waits for one agent, ends that agent as failed. With `--no-limit-wait` the
agent fails at once instead.

### Review the result

1. When `status` is `completed`, read the report and usage:

   ```bash
   dms dream get <dream-id>
   ```

2. Show the output store and its `mount_path`. `<output-store>` is the `memory_store_id`
   under `outputs` in the dream; the input store's `mount_path` is in
   `dms store get team-wiki`:

   ```bash
   dms store get <output-store>
   ```

3. Compare the two directories:

   ```bash
   diff -ru <input mount_path> <output mount_path> | less
   ```

4. Read the output store's `_index.md` and a few of the changed files.

In a good result, `report.inputs_processed` equals `report.inputs_expected`,
`report.failures` is empty, `report.organized` is `true` and `usage.permission_denials` is
`0`; otherwise `report.denials` lists the refused calls (see
[Troubleshooting T-03](10-troubleshooting.md#t-03-the-dream-report-shows-permission-denials)). `report.changes` lists what the organizer merged, renamed or fixed, and
`report.stubs_removed` the stub files that were cleaned up. `report.audit` shows possible
secrets and dead `[[links]]` (`new_secrets` and `new_dead_links` are the ones this dream
added), and `report.protected.restored` any fixed file such as `/_pinned.md` that an agent
changed and the dream wrote back (see [Fixed files](13-reference-cli.md#fixed-files)).
Contradictions the organizer
could not settle appear in the files as lines starting with `CONFLICT:`; search for them with
`grep -r "CONFLICT:" <output mount_path>`.

### Use or discard the output

1. To use the output, mount it in place of `team-wiki`; see
   [Giving your agents the memory](06-mounting-memory.md).
2. To discard it, delete the output store:

   ```bash
   dms store delete <output-store> --yes
   ```

3. When you no longer need the dream in the default list, archive it:

   ```bash
   dms dream archive <dream-id>
   ```

`dms store delete` removes the store's files, versions and git history; `dms store archive`
keeps them and makes the store read-only for good. Archiving a dream hides it from
`dms dream list` but leaves its output store alone. Only a completed, failed or canceled
dream can be archived.

A dream lifts the store's write protection while its agents work and restores the earlier
state when it ends: a store you protected with `dms store protect` is protected again, a
writable store stays writable. A new output store starts as writable as a fresh store.

## Resume a failed or canceled dream

A dream that failed or was canceled keeps what it wrote. `dms dream resume` continues it
instead of starting over:

```bash
dms dream resume <dream-id> --wait
```

The command creates a new dream and prints it like `dms dream create`. The new dream:

- takes the sessions of the old dream that no dream has analyzed into its output store yet.
  A session counts as analyzed when a completed dream had it as input, or when a failed or
  canceled dream finished its analyzer group and the session is not in `report.failures`;
- writes in place into the old dream's output store. For a dream that wrote a new store,
  that is the new store with the partial result; for an in-place dream it is the input
  store. A dream that failed before it had an output store starts over as the old one
  would have;
- uses the old dream's model, instructions and options, such as `--group-size` and
  `--organize-every`;
- names the old dream in `options.resumed_from`.

If every session was analyzed and only the final organizer pass is missing, the new dream is
an organize-only dream (see [Reorganize a store without new sessions](#reorganize-a-store-without-new-sessions)),
so the store still gets its final pass.

`--wait` and `--detach` work as in `dms dream create`, with the same exit codes; with neither,
the new dream stays `pending` until `dms dream run <id>`. Only a `failed` or `canceled` dream
can be resumed. A dream whose process died still shows `running`: cancel it first, as
[Troubleshooting](10-troubleshooting.md) describes.

## Steer a dream with instructions

Pass `--instructions` to tell the dream what to emphasize:

```bash
dms dream create --store team-wiki --sessions-file ids.txt --wait \
  --instructions "Focus on build, test and deploy conventions; skip one-off debugging."
```

Both the analyzers and the organizer receive the text as the developer's preferences, to
apply within their normal method. As in the hosted
[Dreams API](https://platform.claude.com/docs/en/managed-agents/dreams#steer-with-instructions),
instructions work for focus areas and conventions across the store, not for edits to
particular lines. To change one memory, use `dms memory update`; see the
[CLI reference](13-reference-cli.md).

### Standing rules for one store

Some rules belong to the store, not to a run: a store that every project reads may need to
leave out private values, whoever starts the dream. Put them in
`<DMS_HOME>/instructions/<store slug>.md`:

```bash
mkdir -p "$DMS_HOME/instructions"
cat > "$DMS_HOME/instructions/team-wiki.md" <<'TXT'
Never record customer names, e-mail addresses or amounts of money; keep the process.
TXT
```

Every dream of that store then passes the text to the analyzers and the organizer as
`<store_rules>`, ahead of the run's `--instructions`, and the prompt says the rules take
precedence and that values breaking them are to be removed from existing files. That holds
for `dms dream create`, `dms dream organize`, `dms nightly` and `dms inbox run`, and for the
dream of a clone, which follows `metadata.cloned_from` to the source store's file. The
dream's report names the file and its SHA-256 under `store_rules`. The file lies outside the
store, so the dreaming agents cannot change it. Without the file the prompts are unchanged.
A file larger than 16,000 bytes fails the dream instead of being cut.

The rules do not change [fixed files](13-reference-cli.md#fixed-files): the paths that
`mounts.json` preloads and the `--protect` paths. The prompt tells the agents to leave those
files unchanged even when they break the rules, because the dream would write any change back.
Clean a fixed file by hand, for example with `dms memory update`.

## Size a dream for many sessions

These options of `dms dream create` change how the work is split:

| Option | Default | What it does |
|---|---|---|
| `--group-size` | `20` | Sessions per analyzer group. After each group the changes are committed. |
| `--parallel` | `4` (or `DMS_PARALLEL`) | Analyzers that run at the same time within a group. |
| `--organize-every` | `0` | Run a scoped organizer pass once this many memories have changed since the last pass. `0` means only the final pass. |
| `--timeout` | `1800` | Seconds each analyzer may run. Organizer passes get twice as long. |
| `--model` | `sonnet` (or `DMS_MODEL`) | Model alias or id for all agents. `sonnet` resolves to the newest Sonnet. |
| `--organizer-model` | value of `--model` | A different model for the organizer only. |
| `--output-name` | `<store name> dream <date> <suffix>` | Name of the new output store. Ignored with `--in-place`. |

Analyzers in the same group write into the same store at the same time and often create
files on the same topic. The final organizer merges them, but every later group works on a
store that still contains the duplicates. A scoped organizer pass tidies only the files that
changed since the last pass, plus the files they link to and their duplicates, so later
groups start from a cleaner store.

The scoped pass is checked after each group, never after the last one, because the final
pass follows anyway. With `--organize-every 10` and `--group-size 2`, the dream checks after
every second session whether 10 or more memories have changed.

A small experiment led to this option. On one small store with 6 input sessions and group
size 2:

| Organizer runs | List price | Tokens | Time | Answer score |
|---|---|---|---|---|
| Only at the end | $2.41 | 2.27M | 5 min 46 s | 0.76 |
| Scoped pass every 10 changed memories | $2.00 | 1.39M | 4 min 54 s | 0.83 |

The sample is small. A larger migration used
`--group-size 8 --organize-every 40`. For a dream of many sessions, start there and adjust:
a smaller group size commits more often and lets scoped passes run earlier; a larger
`--parallel` finishes sooner but puts more simultaneous load on your plan.

### Dream over more than 100 sessions

A single dream takes at most 100 sessions, as in the hosted Dreams API. When you pass more to
`dms dream create`, it splits them, in the order given, into batches of at most 100 and
creates one dream per batch:

- The first dream is an ordinary dream with your options: it writes a new output store, or
  the input store itself with `--in-place`.
- Every later dream writes in place into the store the first dream writes. Without
  `--in-place` that is the first dream's new output store, which exists only once the first
  dream runs; the later dreams carry `options.chain_into` with the first dream's id and look
  the store up when they start.

All other options apply to every dream of the chain. The command prints
`{"dreams": [...]}` with every dream of the chain instead of a single dream:

| Option | What happens |
|---|---|
| `--wait` | The dreams run one after another in your terminal. The first one that does not complete stops the chain; the later ones stay `pending`. The command exits with status 1 and adds `next`: the commands that continue the chain, `dms dream resume <failed-id> --wait` and `dms dream run-chain <remaining ids>`. |
| `--detach` | One background process runs the whole chain, with the same stop rule, and logs to `<DMS_HOME>/records/<first-dream-id>.log`, which the output names in `log`. |
| neither | The dreams are only created, as `pending`. The output's `run` holds the command that runs them: `dms dream run-chain <id> <id> ...`. |

`dms dream run-chain` takes dream ids in order, runs the pending ones one after another,
skips completed ones and stops at the first that does not complete, with the same output
and exit codes as `--wait`.

## Dream in place

With `--in-place` the dream writes into its input store instead of a new one:

```bash
dms store sync team-wiki
dms dream create --store team-wiki --sessions-file ids.txt --in-place --wait
```

Before the first analyzer starts, the dream records any files that were changed in the
store directly since the last recorded change, as one commit with the actor `external`. It
then tags that commit `pre-dream/<dream-id>` in `team-wiki`'s git history. The dream's
commits and, if it completes, the `dream/<dream-id>` tag follow on top, so you can see and
undo each step; see [History, rollback and redaction](07-history-and-recovery.md).
`report.restore_point` names the tag and its commit.

Run `dms store sync team-wiki --actor <your name>` first if you edited files yourself and
want the commit to carry your name instead of `external`.

If git is not installed, or the store has no commit yet because it is still empty, the dream
copies the store's files to `<DMS_HOME>/records/<dream-id>/store-before/` instead, and
`report.restore_point` gives that path.

### Undo an in-place dream

These steps put `team-wiki` back to the state the dream started from, whether the dream
completed, failed or was canceled. No dream may be running on the store, and no session may
be writing to it.

1. Lift the write protection, because git has to replace files in the store directory. Skip
   this step if the store is not protected:

   ```bash
   dms store protect team-wiki --writable
   ```

2. Restore the files of the tag:

   ```bash
   dms git team-wiki restore --source=pre-dream/<dream-id> --staged --worktree -- .
   ```

   Files the dream created are removed, and files it changed get their old content back.
3. Record the rollback as versions and one commit:

   ```bash
   dms store sync team-wiki --actor rollback
   ```

4. If you lifted the protection in step 1, set it again:

   ```bash
   dms store protect team-wiki
   ```

`dms git team-wiki status --short` now prints nothing, and
`dms git team-wiki diff --stat pre-dream/<dream-id> HEAD` prints nothing either. The dream's
commits stay in the history below the rollback commit, so you can go back to them the same
way.

Use `restore` with `--staged --worktree`, as shown. A plain
`dms git team-wiki checkout pre-dream/<dream-id> -- .` brings back old content but leaves
every file the dream added in place.

Use `--in-place` once you trust the results of dreams on your sessions. Until then, the
default output store lets you compare before and after.

## Clean up old dream records

Each dream leaves a folder `<DMS_HOME>/records/<dream-id>/`. Most of it is small: the report
and one log per agent. Two parts can be large: `inputs/`, if the dream ran with
`--keep-inputs` or its process was killed before it could clean up, and `store-before/`, the
copy of the whole store that in-place dreams made before they used git tags.

1. List what would be removed:

   ```bash
   dms dream prune-records --dry-run
   ```

2. Remove it:

   ```bash
   dms dream prune-records
   ```

The command looks only at dreams that ended (`completed`, `failed` or `canceled`) more than
30 days ago; `--older-than-days N` changes the age. It deletes their `store-before/` and
`inputs/` folders and prints each folder with its size in `bytes`, followed by the total
`bytes` freed. It never touches a `pending` or `running` dream, the logs or `report.json`.
The original transcripts stay in `<DMS_HOME>/sessions/`.

## Reorganize a store without new sessions

`dms dream organize --store team-wiki` runs only the final organizer pass over the store, in
place, and records it as a dream like any other (git commit, tag `dream/<id>`). Use it after
changing instructions, or to give an index that has grown past 20 KB its levels without
waiting for new sessions. The organizer merges the duplicates it notices in that one pass;
on a store of a few hundred files it reaches only part of them, so it does not replace a
de-duplication by hand or a dream with instructions that ask for one. Open contradictions
stay as `CONFLICT` lines; `dms conflicts team-wiki` lists them with file and line.
`--instructions`, `--model` and `--detach` work as in
`dms dream create`. It always waits for the result unless you pass `--detach`; there is no
`--wait` option. This command has no counterpart in the Dreams API, which always takes
sessions.

## Dream every night

`dms nightly` imports the sessions that changed since its last successful run and dreams
over them in place:

```bash
dms nightly --store team-wiki --source claude-code,codex --project my-app
```

- **Window.** The first run takes the last 24 hours. Each later run starts where the last
  successful one started. `--since` overrides the start. The time of the last run is kept in
  `<DMS_HOME>/nightly-<store slug>.json`, or in `<DMS_HOME>/nightly-<name>.json` with
  `--state <name>`.
- **Sources.** `--source` defaults to `claude-code,codex,agy`. `--project` skips sessions
  without a project path, which includes all Antigravity sessions; leave `agy` out when you
  filter by project. Several projects can feed one store:
  `--project my-app,my-lib` or `--project my-app --project my-lib`. `--exclude-project`
  leaves out sessions below such a path, for example `--exclude-project my-app/.cache`
  when a tool starts its own `claude -p` sessions there.
- **Notes.** A source `text:<glob>` adds note files, for example
  `--source 'claude-code,codex,text:~/notes/**/*.md' --exclude-text MEMORY.md`. Each file is
  one session; a file is dreamed over again whenever its content changes. The first night
  takes only the files changed in its window. Files under `<DMS_HOME>` are never taken, even
  when the glob covers them: inbox notes belong to `dms inbox run`. Details:
  [Notes in the nightly run](13-reference-cli.md#notes-in-the-nightly-run).
- **Two runs into one store.** To add Antigravity sessions to a store that is fed by a
  project filter, give it a second run without `--project` and with its own `--state`, so
  the two runs keep separate windows:

  ```bash
  dms nightly --store team-wiki --source claude-code,codex --project my-app
  dms nightly --store team-wiki --source agy --state agy
  ```

  The second run keeps its window in `<DMS_HOME>/nightly-agy.json`. Without `--state`
  both would share `nightly-team-wiki.json`, and each run would move the start of the
  other's next window.
- **Batches.** More than 100 new sessions become a chain of dreams of up to 100 each, as with
  `dms dream create`. Every dream runs in place, with a group size of 20 and the same model
  for analyzers and organizer. `--model`, `--instructions`, `--organize-every` and
  `--parallel` work as for `dms dream create`.
- **Failures.** If a dream of the night does not complete, the chain stops, the dreams after
  it are canceled, and the command exits with status 1. The old window is kept for the next
  run. To finish the failed dream's sessions, run `dms dream resume <dream-id> --wait` with
  the id from the output.
- **Dreams that died.** A dream whose process was killed (a closed terminal, a reboot) stays
  `running` in the records. Before it imports anything, `dms nightly` cancels such dreams and
  resumes those of its store, so their sessions are not lost; the output lists them under
  `recovered`. A dream that had no organizer pass and nothing left to analyze, such as an
  inbox correction dream, is only canceled. `--no-recover` turns this off.
- **Cost.** `--max-cost 20` stops the night once its dreams have used 20 US dollars at list
  price. The dream that reaches the limit ends `failed` with `cost_limit`, and the next night
  continues where it stopped.

To run it at 1 AM, add a line to your crontab (`crontab -e`). Use full paths, because cron
does not load your shell profile or virtual environment:

```cron
0 1 * * * DMS_CLAUDE_BIN=/full/path/to/claude /full/path/to/.venv/bin/dms nightly --store team-wiki --source claude-code,codex --project my-app >> ~/dms-nightly.log 2>&1
```

If the cron job cannot use your interactive login, store a token from `claude setup-token`
as described in [Before you start](#before-you-start).

To share the store with other machines, add `&& /full/path/to/.venv/bin/dms store push
team-wiki` to the same line: the push then runs only after a night whose dreams all
completed. The other machines pull a read-only copy; see
[Share a store with other machines](07-history-and-recovery.md#share-a-store-with-other-machines).

## Feed a store through its inbox

Automation and other agents can hand a store notes without a session: they drop one Markdown
file per item into `<DMS_HOME>/inbox/<store slug>/`, and `dms inbox run` takes them in. Run
`dms inbox plan` first to see what would happen; it imports, dreams and moves nothing.

```bash
dms inbox plan team-wiki     # JSON: each note, its action and status
dms inbox run team-wiki      # or without a store name: every inbox folder
dms inbox run --max-cost 5 --protect /team/policy.md   # one budget, extra fixed files
```

`--max-cost USD` is one cost limit for the whole run, every store and note together. Notes
left when it is reached stay in the inbox for the next run, which then exits with status 1.
`--protect PATH` works as in `dms nightly`: the inbox's dreams keep that file fixed, and
removal and correction notes that name it are rejected. Before it reads a store's notes, the
run cancels that store's stale dreams (left `running` by a run that was killed) and runs what
is left of them, so their notes are not dreamed a second time.

A note's frontmatter decides what happens to it:

| Note | What `dms inbox run` does |
|---|---|
| No frontmatter, or no `action` (`action: note` also works) | Imports it as a `text` session and dreams it into the store in place, with a built-in inbox instruction plus the store's own `<DMS_HOME>/instructions/<slug>.inbox.md`. |
| `action: remove`, `targets`, `reason` | Deletes the target memory files without a model. Their lines in `_index.md` files go too; links left in other files are listed as `dangling_links`. |
| `action: correct`, `targets`, `reason`, and a body saying what to change | Dreams each correction note on its own: one in-place dream per note, with an instruction that limits the agent to the note's target files, and no organizer pass. Files that note's dream changed outside the note's own targets and `_index.md` are listed as `out_of_scope` in the note's result. |

A removal request looks like this; targets may be written as `page`, `page.md`,
`/group/page.md` or `[[group/page]]`, inline as here or as a `- item` list:

```markdown
---
action: remove
targets: [old-deploy-notes, /ops/legacy-vpn.md]
reason: replaced by the 2026-12 runbook
---
Optional text for the record.
```

Before a removal the store's history is tagged `pre-inbox/<time>-<note>`, and each deletion
commit carries the reason. The note's `<note>.result.json` lists the commands that bring a
file back in `undo_steps` (and joined with `&&` in `undo`). No dream may be running on the
store while you follow them.

1. Lift the write protection, because git has to replace files in the store directory. Skip
   this step if the store is not protected (`undo_steps` then leaves it out):

   ```bash
   dms store protect team-wiki --writable
   ```

2. Restore the file from the tag; `<file>` is its path inside the store, such as
   `ops/legacy-vpn.md`:

   ```bash
   dms git team-wiki -- checkout pre-inbox/<time>-<note> -- <file>
   ```

3. Record it as a version:

   ```bash
   dms store sync team-wiki
   ```

4. If you lifted the protection in step 1, set it again:

   ```bash
   dms store protect team-wiki
   ```

`dms memory get team-wiki --path /<file>` prints the file again. Its old line in `_index.md`
is not restored; add it back by hand or let the next dream's organizer do it.

Handled notes move to `done/<YYYY-MM>/`; a removal or correction leaves
`<note>.result.json` next to it and a line in `<DMS_HOME>/records/inbox-actions.jsonl`.
A note name can be used again. Once a note is filed, its name is free: the next note under
that name is a new note and gets its own dream, even when it is an identical copy with the
same modification time (as `cp -p` or `rsync -t` leave it). If `done/<YYYY-MM>/` or
`rejected/` already holds that name, the note is filed as `<note>-2.md` (then `-3`, …) with
its result next to it, and the result's `filed_as` names the file; nothing filed earlier is
overwritten. Only a note that was dreamed but not yet moved, because a run stopped in between,
is moved without a second dream; its result names the earlier dream.

A note with invalid frontmatter, a special file (`_index.md`, `_pinned.md`, …) or a target
the store never had moves to `rejected/` with the reason and changes nothing; the run then
exits with status 1. A removal or correction note whose target is a
[fixed file](13-reference-cli.md#fixed-files) (a path that `mounts.json` preloads from the
store, or a `--protect` path) is rejected the same way: change such a file by hand. A
correction or plain note whose dream fails stays in the inbox for the next run. Files whose
names start with `_` or `.` are not read as notes.

The `status` in a correction's result says how far it can be trusted:

| Status | Meaning |
|---|---|
| `applied` | The note's dream completed and changed at least one of its targets. |
| `not_applied` | The dream changed none of the targets, or wrote a target back as a fixed file (`restored`). The note is filed and the run exits with status 1; send a new note or edit the file by hand. |
| `applied_unverified` | The note's dream is from an earlier run that was stopped and did not complete. Later dreams may have changed the store since, so no `changed` list is given; check with `dms git <store> -- diff <restore_point>`. Also when the dream changed none of the targets but continued a stopped dream of the note, which may have made the change already: `earlier_dreams` names those dreams and `restore_point` is the first one's. |

Removals and corrections can be switched off without touching the notes: set
`DMS_INBOX_ACTIONS_DISABLED=1`, or create the file `<DMS_HOME>/inbox/.actions-disabled`.
Such notes then stay in the inbox untouched; plain notes still go in. A stale correction dream
of a stopped run is then only canceled, not resumed; its note is dreamed anew once the switch is
off.

## Measure whether the memory improves

`dms eval` asks your stores a fixed set of questions and lets a judge score the answers. Each
run is kept in a history, so you can see whether the scores rise as dreams add to the store.

1. Write a questions file: a JSON list in which every entry has `id`, `domain`, `question`
   and `facts`, the key facts a good answer states. `domain` names the store that should know
   the answer, by name or slug. Start from `scripts/eval/questions.example.json`:

   ```json
   [{"id": "ex-1", "domain": "team-wiki",
     "question": "Which database does the reporting service use, and since when?",
     "facts": ["PostgreSQL 16", "since the migration on 2026-03-02"]}]
   ```

2. Run it:

   ```bash
   dms eval --questions my-questions.json
   ```

3. Run it again after the next dreams, and look at the trend:

   ```bash
   dms eval history --store team-wiki
   ```

For each question one isolated agent answers with only the store directories and the file
tools Read, Glob and Grep, and a judge agent counts how many key facts the answer states.
Both use Sonnet unless you pass `--model`. If a store named `general` exists, it is mounted
next to the question's store. `--store-map ops=team-wiki` sends the questions of domain `ops`
to the store `team-wiki`. A domain that names no store stops the command before any agent
runs.

The output names the results file (`DMS_HOME/eval/results-<time>.json` unless you pass
`--out`) and the summary per system: `mean_score` (share of key facts stated),
`contradictions`, `mean_cost_usd`, `mean_input_tokens`, `mean_seconds`, `mean_turns` and
`not_found` (answers that say `not found`). Every run also appends one line to
`DMS_HOME/eval/history.jsonl`, with each store's git HEAD and memory count next to the
scores. `dms eval history` lists those lines, oldest first, with `scores` per system and
`change`, the difference to the line before.

Scores from one run vary. `--runs 2` asks each question twice. A run that failed part-way
can be finished with `--resume <results file>`: graded answers are kept, the rest run again.
Each answer and each grade is a Claude Code call, so a run of 20 questions costs about 40
calls per run.

To score every night after the dreams, add `--eval-questions my-questions.json` to
`dms nightly`. The evaluation runs only when the night had new sessions and all its dreams
completed; questions whose domain names no store are asked of the nightly store. A failed
evaluation is reported under `eval` in the output and does not change the exit code.

## Check that it worked

- `dms dream get <dream-id>` shows `"status": "completed"` and `"error": null`.
- `report.inputs_processed` equals `report.inputs_expected`, and `report.organized` is
  `true`.
- `dms store log <output-store> --limit 1` shows `tag: dream/<dream-id>` in `refs`.
- The dream's records are in `<DMS_HOME>/records/<dream-id>/`: `report.json` and one log per
  agent under `logs/`. The read-only copies of the session transcripts in `inputs/` are
  deleted when the dream ends, whatever its status. Pass `--keep-inputs` to
  `dms dream create` to keep them.

If the status is `failed`, the `error.type` names the reason:

| `error.type` | Meaning |
|---|---|
| `inputs_not_processed` | At least one analyzer did not finish; `report.failures` names the session and the reason, such as a timeout. |
| `organizer_failed` | The final organizer pass did not finish. |
| `internal_error` | Something else went wrong; `error.message` has the exception. |

The output store keeps the partial result in all three cases. Once the cause is fixed,
continue with `dms dream resume <dream-id> --wait`; see
[Resume a failed or canceled dream](#resume-a-failed-or-canceled-dream).
[Troubleshooting](10-troubleshooting.md) covers the usual causes, and
[Privacy, cost and agent isolation](08-privacy-cost-and-isolation.md) explains what the
agents may and may not do.
