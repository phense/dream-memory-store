# Glossary: Dream-Memory-Store documentation

- Documentation ID: `dms-docs`
- Artifact path: `docs/writing/dms-docs/glossary.md`
- Rule: one term per concept, one concept per term.

| Term | Definition | Avoid | First use | UI label |
|---|---|---|---|---|
| memory store (store) | A named directory of small linked Markdown files plus its records (memories, versions, git history). | knowledge base, wiki store, vault | C-010 | `dms store` |
| memory | One file in a store, addressed by `mem_…` id and path. | note, page (except "wiki page" in prompt quotes), entry | C-020 | `dms memory` |
| mount | The store's directory as an agent sees it, with access `read_only` or `read_write`. | volume, share | C-020 | `--store <s>:read_only` |
| mount note | The short text placed in an agent's context that names each mounted store, its path, access and instructions. | system prompt addition | C-060 | `dms mount-note` |
| session | One imported transcript of an agent conversation, from any supported source. | conversation, chat, log | C-020 | `dms session` |
| source | The adapter that reads sessions of one kind (`claude-code`, `codex`, `agy`, `chatgpt`, `claude-ai`, `text`, `agentic-rag-docs`, `agentic-rag-spool`). | provider, connector | C-040 | `dms session sources` |
| dream | One run that reads a store and 1-100 sessions and writes an improved store. | consolidation run, job | C-020 | `dms dream` |
| analyzer | The agent that reads one session during a dream and updates the store. | worker, extractor | C-020 | |
| organizer | The agent that cleans up the store after analyzers (duplicates, links, index, conflicts). | curator | C-020 | |
| organizer pass | One organizer run; scoped (limited to changed files) or final (whole store). | | C-050 | `--organize-every` |
| in place | A dream that writes into its input store after a snapshot, instead of a new output store. | | C-050 | `--in-place` |
| version | An immutable record (`memver_…`) of one memory change with operation and actor. | revision | C-070 | `dms version` |
| change | One commit-sized unit of recorded versions (`memchg_…`), committed to git. | changeset | C-070 | |
| actor | Who made a change, e.g. `cli`, `<dream>:analyzers:group2`, `session:<id>`, `external`. | author (except git author field) | C-070 | |
| sync | Recording what agents wrote directly in a mount as versions and one commit. | scan, refresh | C-070 | `dms store sync` |
| redaction | Scrubbing a version's content while keeping who changed what and when; rewrites git history. | deletion | C-070 | `dms version redact` |
| `_index.md` | The store's table of contents that agents read first. | TOC file | C-020 | |
| `_pinned.md` | Optional small file whose text can be preloaded into every mount note. | | C-060 | `:preload` |
| DMS_HOME | The data directory (default `~/.local/share/dream-memory-store`). | data dir | C-030 | `--home` |
| Claude Managed Agents | Anthropic's hosted agent platform whose memory stores and dreams this project reproduces locally. | CMA (except in links) | C-010 | |
