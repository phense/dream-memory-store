# Dream-Memory-Store

### Memory stores and dreaming from Claude Managed Agents, running on your own machine.

Your coding agents read their long-term memory as a folder of small, linked Markdown
files. Every so often a dream reads the sessions you had since the last one and rewrites
that folder: new facts go in, duplicates merge, stale claims get corrected or marked as
conflicts. The dreaming agents are the newest Sonnet, logged in with your own Claude
account. Dream-Memory-Store needs no API key, database server or hosted service.

[![tests](https://github.com/phense/dream-memory-store/actions/workflows/tests.yml/badge.svg)](https://github.com/phense/dream-memory-store/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![version](https://img.shields.io/badge/version-0.1.0-informational.svg)](pyproject.toml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![dependencies: none](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen.svg)](pyproject.toml)

## Where this comes from

Anthropic describes memory stores and dreams for its hosted agent platform, Claude Managed
Agents, and publishes a cookbook that shows the dreaming workflow end to end. This project
rebuilds that design for local use. Read the originals first if you want the reasoning
behind it:

| Original | What it describes |
|---|---|
| [Managed Agents: Memory](https://platform.claude.com/docs/en/managed-agents/memory) | Memory stores mounted as directories, memories, versions, preconditions, redaction, access modes, limits |
| [Managed Agents: Dreams](https://platform.claude.com/docs/en/managed-agents/dreams) | The dream resource: a store plus up to 100 sessions in, an improved store out |
| [Cookbook: Dreaming with a dynamic workflow](https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow) | Analyzers per transcript, an organizer pass, the wiki layout with `_index.md` |
| [The cookbook notebook on GitHub](https://github.com/anthropics/claude-cookbooks/blob/main/managed_agents/CMA_dreaming_with_a_dynamic_workflow.ipynb) | The runnable version, including the prompts this project ships unchanged |

What is different here, and why, is listed in
[Differences from Claude Managed Agents](docs/15-differences-from-managed-agents.md). The
short version:

- **Local instead of hosted.** Stores are directories under `DMS_HOME`, records live in one
  SQLite file, and the dreaming agents run as `claude -p` processes on your machine.
- **Your Claude login instead of an API key.** The agents use the Claude Code login you
  already have. `--model sonnet` always resolves to the newest Sonnet, for analyzers and
  organizer alike.
- **Sessions from more than one agent.** Claude Code, Codex, Antigravity, ChatGPT and
  claude.ai exports, plain notes and [agentic-rag](https://github.com/phense/agentic-rag)
  all feed the same dream. Sonnet does the dreaming either way.
- **No lead agent.** The cookbook lets a Sonnet lead agent write and start the workflow.
  Here plain Python runs the same steps, which costs no tokens and cannot drift.
- **Git history per store.** Next to the versions the API keeps, every store has its own
  git repository. The system commits by itself whenever a change is complete and tags each
  finished dream.

## How it fits together

```mermaid
flowchart LR
    src["Sessions<br/>Claude Code, Codex, Antigravity,<br/>ChatGPT, claude.ai, notes, agentic-rag"]
    reg["Session registry"]
    subgraph dream["Dream"]
        an["Analyzers<br/>one per session"] --> org["Organizer"]
    end
    store["Memory store<br/>Markdown + _index.md<br/>versions + git"]
    agents["Your agents"]
    src -->|dms session import| reg -->|1 to 100 sessions| dream
    store -->|read| dream -->|write| store
    store -->|mount note| agents
```

*Alt text: Sessions from several agents feed a dream that improves a memory store, which
agents then read as a directory.*

Agents read the store with their normal file tools: `_index.md` first, then the linked files
they need. There is no MCP server in between; the upstream docs mount stores as directories
too ([decision record](docs/decisions/0001-direct-file-access-not-mcp.md)).

## Quick start

You need Python 3.11 or later, git, and Claude Code logged in to your account.

```bash
git clone https://github.com/phense/dream-memory-store.git
cd dream-memory-store
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

dms store create team-wiki --description "What our agents learned"
dms session import claude-code --since 7d --project my-app
dms session list --project my-app            # pick the session ids you want
dms dream create --store team-wiki --sessions <id>,<id>,<id> --in-place --wait
dms install --claude --store team-wiki:read_only:/_pinned.md
dms doctor
```

`dms install --claude` adds the SessionStart hook and the permission rules to
`~/.claude/settings.json`, so every new Claude Code session gets the store's mount note.
`dms install --codex` and `dms install --agy` do the same for Codex and Antigravity, and with
`--routes` the hooks pick each project's stores from `mounts.json` in the data directory;
[Giving agents the memory](docs/06-mounting-memory.md) covers both.
`dms doctor` checks the login, git, disk space and the stores.

Automation can also hand a store notes without a session: one Markdown file per item in
`DMS_HOME/inbox/<store>/`, taken in by `dms inbox run`. A note with frontmatter
`action: remove` or `action: correct` deletes or corrects named memory files instead, with a
git tag to undo it; the note's result lists the undo commands, including lifting and
restoring the store's write protection. See
[Feed a store through its inbox](docs/05-running-dreams.md#feed-a-store-through-its-inbox).
[Standing rules](docs/05-running-dreams.md#standing-rules-for-one-store) per store, such as
"never record private values", go in `DMS_HOME/instructions/<store>.md` and reach every
dream of that store.

[Quick start: your first dream](docs/03-quick-start.md) walks through each step and shows
the output.

## Documentation

| Guide | Start here |
|---|---|
| User guide | [What it is](docs/01-what-is-dream-memory-store.md) · [Mental model](docs/02-mental-model.md) · [Quick start](docs/03-quick-start.md) · [Importing sessions](docs/04-importing-sessions.md) · [Running dreams](docs/05-running-dreams.md) · [Giving agents the memory](docs/06-mounting-memory.md) · [History and redaction](docs/07-history-and-recovery.md) · [Privacy, cost, isolation](docs/08-privacy-cost-and-isolation.md) · [Migrating from agentic-rag](docs/09-migrating-from-agentic-rag.md) · [Troubleshooting](docs/10-troubleshooting.md) |
| Developer guide | [Architecture](docs/11-architecture.md) · [Contributing](docs/12-contributing.md) |
| Reference | [CLI](docs/13-reference-cli.md) · [Data layout and Python API](docs/14-reference-data-and-python-api.md) · [Differences from Managed Agents](docs/15-differences-from-managed-agents.md) |

The full index is in [docs/README.md](docs/README.md).

## Status

Version 0.1.0. The store API, session import, dreams, mounting and git history are covered
by tests that use a fake runner and spend no tokens (`python3 -m pytest -q`). Real runs so
far: the cookbook's 11 example transcripts (completed, no permission denials, about 76 s and
$1.34 at list price) and the migration of a multi-domain agentic-rag installation. A first,
small comparison with agentic-rag on the same questions is in
[Migrating from agentic-rag](docs/09-migrating-from-agentic-rag.md); a full comparison is
still open.

## License

MIT, see [LICENSE](LICENSE). The analyzer and organizer prompts in
`dream_memory_store/prompts/` are Anthropic's cookbook prompts, also MIT, with their own
notice in [LICENSE-anthropic-cookbooks](dream_memory_store/prompts/LICENSE-anthropic-cookbooks).
This project is not affiliated with or endorsed by Anthropic.
