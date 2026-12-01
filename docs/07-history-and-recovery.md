---
id: C-070
title: History, rollback and redaction
type: task
doc_id: dms-docs
readers: [R1]
status: drafted
version: 0.1.0
depends_on: [C-020]
assets: []
last_reviewed: unreviewed
summary: See who changed what in a store, roll back one memory or a whole store, scrub a leaked secret from versions and git, prune old versions, and share a store through a git remote.
---

# History, rollback and redaction

## Goal

You can answer "who changed this, and when?", put back an earlier state of one memory or of
the whole `team-wiki` store, and remove text that must not stay in the history, such as a
leaked password.

## What is recorded

Every change to a memory, whoever made it, produces a **version** (`memver_…`): the path,
the operation (`created`, `modified`, `renamed` or `deleted`), the full content, the actor
and the time. Versions that were written together form one **change** (`memchg_…`), and each
change becomes one git commit. This mirrors the version API of Claude Managed Agents
([upstream memory docs](https://platform.claude.com/docs/en/managed-agents/memory)); the git
history is a local addition.

Each store has its own git repository at `DMS_HOME/git/<slug>.git`. Its work tree is the
store's directory, but the repository itself lies outside it, so agents never see a `.git`
folder in their Glob or Grep results. Nobody commits by hand. The system commits when a unit
of change is complete:

| When | Actor (git author) | Commit message |
|---|---|---|
| `dms memory create`, `update` or `delete` | `cli` | `cli: create /deploy.md`, `cli: update …`, `cli: move … -> …`, `cli: delete …` |
| An analyzer group of a dream finishes | `<dream>:analyzers:group<n>` | each analyzer's own summary, then the list of files |
| An organizer pass finishes | `<dream>:organizer:scoped<n>` or `<dream>:organizer:final` | the organizer's list of changes, then the files |
| The stub sweep removes `MOVED TO` stubs | `<dream>:stub-sweep` | the removed files |
| A dream writes a new output store | `<dream>:clone` (versions only) | no commit: the new store starts with the input store's git history, so the copied files are already committed |
| A Claude Code session with a `read_write` mount answers or ends | `session:<id>` | `Written during session <id> (Stop).` and the files |
| `dms store sync` | the `--actor` you give (default `manual`) | the files |
| `dms store import` | `import` | the files |
| Files someone changed in the directory without syncing | `external` | recorded before the next `dms memory` write, clone or in-place dream |

A sync that finds no change makes no commit. A completed dream also gets the git tag
`dream/<dream id>` on the store it wrote. An in-place dream tags the commit it starts from
`pre-dream/<dream id>`, whatever its outcome.

Unsynced edits are attributed to whoever syncs next. If you edit files in the store directory
yourself, run `dms store sync team-wiki --actor <your name>` afterwards, so your edits are
not mixed into the next dream's first analyzer commit.

If git fails, the write itself still succeeds and `dms` prints
`dream-memory-store: git history of team-wiki not updated: …` on standard error. The next
commit stages the whole directory, so the history catches up by itself.

## Before you start

- `dms` installed and a store with some history. The examples use `team-wiki`.
- `jq`, to pull the content out of a version's JSON. Any JSON tool works.
- For a whole-store rollback: no dream running on the store, and no session writing to it.

## Steps

### See what changed

1. List the newest commits of the store:

   ```bash
   dms store log team-wiki --limit 20
   ```

   Each entry shows `commit`, `actor`, `date`, `subject`, `refs` (branch and `dream/…` tags)
   and a short `stat` line. `--limit` defaults to 20.
2. Show the full diff of one file through git:

   ```bash
   dms git team-wiki log -p -- deploy.md
   ```

   `dms git <store>` runs any git command on the store's repository, with the store
   directory as the work tree. Paths are relative to the store, without a leading slash.
3. Find the memory id and its versions through the version records:

   ```bash
   dms memory get team-wiki --path /deploy.md
   dms version list team-wiki --memory <mem_id>
   ```

   `dms version list` shows the newest versions first (default `--limit 50`), each with
   `id`, `operation`, `actor`, `created_at` and `redacted_at`.

You now know which version or commit holds the state you want back.

### Roll back one memory

There is no restore command, as in Managed Agents: you read the old content and write it
back as a new version.

1. Save the content of the version you want:

   ```bash
   dms version get team-wiki <memver_id> | jq -r .content > old.md
   ```

2. Write it back to the live memory:

   ```bash
   dms memory update team-wiki <mem_id> --file old.md
   ```

   If the memory was deleted in the meantime, create it again instead:
   `dms memory create team-wiki /deploy.md --file old.md`.
3. Check the result:

   ```bash
   dms version list team-wiki --memory <mem_id> --limit 1
   ```

The newest version is a `modified` (or `created`) version with the actor `cli`, and the
history before it stays intact.

### Roll back the whole store to an earlier state

Use this, for example, to undo an in-place dream. The target can be a `pre-dream/<id>` tag,
which marks the state an in-place dream started from, a `dream/<id>` tag or any commit from
`dms store log`.

1. Lift the filesystem protection, because git must replace files in the store directory:

   ```bash
   dms store protect team-wiki --writable
   ```

2. Let git restore the directory to the target:

   ```bash
   dms git team-wiki restore --source=pre-dream/<dream id> --staged --worktree -- .
   ```

   Files that did not exist at the target are removed; files that changed get their old
   content back. `git checkout <target> -- .` does not remove files, so use `restore` as
   shown.
3. Record the rollback as versions and one commit:

   ```bash
   dms store sync team-wiki --actor rollback
   ```

   The output lists what came back (`created`), what changed (`modified`) and what went
   away (`deleted`).
4. If the store was protected before, protect it again: `dms store protect team-wiki`.

The rollback is now a normal change on top of the history: the commit `rollback: …` shows
it, and the newer states are still in the history should you want them back.

In-place dreams from before the `pre-dream/` tags, and in-place dreams on a machine without
git or on a store without any commit, copied the store to
`DMS_HOME/records/<dream id>/store-before/` instead of tagging it. `report.restore_point` of
the dream says which of the two it has. Compare such a copy with the current store directory
using `diff -r`.

### Scrub text from the history

1. Write a new version first. The current version of a live memory cannot be redacted, so
   replace the secret in the memory itself:

   ```bash
   dms memory update team-wiki <mem_id> --content "The deploy token is in the password manager."
   ```

2. Find every older version of the memory that still holds the text:

   ```bash
   dms version list team-wiki --memory <mem_id>
   ```

3. Redact each of them:

   ```bash
   dms version redact team-wiki <memver_id>
   ```

   The output shows the version with `"content": null` and a `redacted_at` time. The path,
   operation, actor, size and content hash stay, so the audit trail keeps who changed what
   and when.
4. Confirm the text has left git as well:

   ```bash
   dms git team-wiki log -p -- <path without leading slash> | grep -c '<a word from the secret>'
   ```

   The count is `0`. Where the redacted text used to be, git shows
   `[redacted <memver_id> at <time>]`.

Redaction rebuilds the store's git repository from the version records: the old repository is
replaced, so the text is gone from every commit. The commit ids change, and the `dream/…`
and `pre-dream/…` tags are set again on the rebuilt commits. Copies of the repository
made before the redaction still hold the text.

Redaction does **not** reach these places, which can hold the same text:

- `DMS_HOME/records/<dream id>/store-before/`, the copy of the store that in-place dreams
  made before the `pre-dream/` tags, or without git. Newer in-place dreams tag the git
  history instead, and redaction cleans those tags with everything else. Delete an old folder
  by hand, or remove all of them after 30 days with `dms dream prune-records`.
- `DMS_HOME/records/<dream id>/inputs/`, if the dream ran with `--keep-inputs` or was killed
  before it ended; `DMS_HOME/records/<dream id>/logs/`; and
  `DMS_HOME/sessions/<session id>.txt`. These matter if the text came from a session
  transcript.
- Exports you made with `dms store export`.
- The store's remote and every pulled copy. Push the rebuilt history with
  `dms store push team-wiki --force`, then replace each copy (see
  [Share a store with other machines](#share-a-store-with-other-machines)); a pulled copy's
  own version records keep the text until the copy is deleted.

[Privacy, cost and agent isolation](08-privacy-cost-and-isolation.md) lists all copies of
session text.

### Rebuild the git history

1. Run the rebuild for stores whose history is missing or out of step, for example stores
   created before git history existed:

   ```bash
   dms store git-rebuild team-wiki
   ```

2. Read the result. It names the store, the number of commits replayed from the versions
   (`commits`) and the new `head`.
3. Check that the directory and the history agree:

   ```bash
   dms git team-wiki status --short
   ```

   The output is empty.

### Prune old versions

1. Drop versions older than a number of days (default 30):

   ```bash
   dms version prune team-wiki --days 30
   ```

2. Read the count in `"pruned"`. Each memory keeps its three most recent versions, whatever
   their age, so a memory that changes rarely keeps its history.
3. If the pruned content must also leave git, run `dms store git-rebuild team-wiki`.
   Pruning alone only changes the version records; the git history keeps every commit
   until you rebuild it.

Pruning never runs by itself. The 30-day default matches the retention Managed Agents
describes for versions.

### Share a store with other machines

A store's git history can be pushed to a git remote and pulled on other machines. The model
is a hub: one machine dreams over the sessions and pushes, and every other machine pulls a
read-only copy. Two machines that both dream into the same store are not supported; their
histories diverge and the next pull is refused.

On the machine that dreams:

1. Create an empty repository on your git server, or a bare one on a shared disk:

   ```bash
   git init --bare /srv/git/team-wiki.git
   ```

2. Record it as the store's remote:

   ```bash
   dms store remote team-wiki /srv/git/team-wiki.git
   ```

3. Push the history and the tags:

   ```bash
   dms store push team-wiki
   ```

4. Push again after each dream, for example as the next line after `dms nightly` in the same
   cron job.

`dms store remote` stores the URL in the store's metadata (`remote`) and as the git remote
`origin` of the store's repository; without a URL it prints the current one, and `--unset`
removes it. Any URL git accepts works, such as `ssh://`, `https://` or a path. Push and pull
use your git configuration and SSH settings, so credential helpers and SSH keys work as in
any git command. `dms store push` pushes `main` and all tags (`dream/…`, `pre-dream/…`). It
refuses while the store's directory holds changes that are not committed yet; run
`dms store sync team-wiki` first.

If you fetch or mirror a store's repository `DMS_HOME/git/team-wiki.git` directly, for
example over SSH, and git fails with `Invalid path` after the data directory has moved, see
[Troubleshooting T-07a](10-troubleshooting.md#t-07a-git-fails-with-invalid-path-after-moving-the-data-directory).

On each machine that reads:

1. Create a store for the copy. Its name does not have to match:

   ```bash
   dms store create team-wiki
   ```

2. Point it at the same remote and pull:

   ```bash
   dms store remote team-wiki ssh://git.example.com/team-wiki.git
   dms store pull team-wiki
   ```

3. Protect the copy and mount it `read_only`:

   ```bash
   dms store protect team-wiki
   dms install --claude --store team-wiki:read_only
   ```

4. Pull every night, for example with a cron line such as
   `30 6 * * * /path/to/.venv/bin/dms store pull team-wiki`.

`dms store pull` fetches the remote and moves the copy forward to the remote's `main`, only
as a fast-forward. It then records what arrived as versions with the actor
`pull:<remote URL>`, without a user name or password in the URL. The copy's git history is
the hub's history, commit for commit: the pull adds no commit of its own. A protected copy
stays protected; the pull lifts the protection for the update and restores it.

The pull refuses in two cases:

- The copy's directory holds files that differ from its history. A pulled copy must not be
  written locally; remove the changes, or sync and push them from the hub.
- The histories have diverged: the copy has commits the remote lacks, or the hub rewrote its
  history. A redaction, `dms store git-rebuild` and `dms version prune` followed by a rebuild
  all rewrite the history. After such a rewrite the hub needs `dms store push team-wiki
  --force`, and each reading machine starts a fresh copy: `dms store delete team-wiki --yes`,
  then the three steps above.

## Check that it worked

- `dms store log team-wiki --limit 1` shows your latest change with the actor you expect.
- After a rollback, the files in the store directory match the target:
  `dms git team-wiki diff --stat dream/<id> HEAD` prints nothing.
- After a redaction, `dms version get team-wiki <memver_id>` shows `"content": null`, and the
  `grep` in the redaction block finds nothing.

If `dms` reports `git history … not updated` again and again, or a write is refused because
the store is protected, see [Troubleshooting](10-troubleshooting.md). Every command and
option is listed in the [CLI reference](13-reference-cli.md).
