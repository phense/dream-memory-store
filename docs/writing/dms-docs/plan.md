# Documentation Plan: Dream-Memory-Store documentation

## Stable work ID

- Documentation ID: `dms-docs`
- Artifact path: `docs/writing/dms-docs/plan.md`
- Glossary: `docs/writing/dms-docs/glossary.md`
- Asset manifest: `docs/writing/dms-docs/assets.md`
- Content root: `docs/` (numbered chapters, as in phense/agentic-rag) plus the root `README.md`
- Status: Planned

## Scale decision

- Scale: Large
- Evidence: 15 chapters plus README; two reader groups (users and contributors) with separate
  reading paths; shared terms (store, mount, dream, session, version, change, organizer pass)
  that every chapter uses; three delegated authors.
- Documentation language: English (public repository; the sibling project agentic-rag is English).
- Source-of-truth systems: repository state of release 0.1.0 on `main`,
  package version 0.1.0, `dream_memory_store/` and `scripts/`. Upstream references:
  - https://platform.claude.com/docs/en/managed-agents/memory
  - https://platform.claude.com/docs/en/managed-agents/dreams
  - https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow
  - https://github.com/anthropics/claude-cookbooks/blob/main/managed_agents/CMA_dreaming_with_a_dynamic_workflow.ipynb

## Readers

| Reader ID | Role and prior knowledge | Goal when reading | Interface and version |
|---|---|---|---|
| R1 | Developer or admin who uses Claude Code, Codex or Antigravity daily; comfortable with a shell, Python and git; has never used Claude Managed Agents | Give their agents a memory that improves with use, run dreams on their own sessions, keep cost and data under control | Linux or macOS shell, Python ≥ 3.11, Claude Code CLI logged in |
| R2 | Contributor who wants to change or extend the code (new session adapter, prompt update, new hook) | Understand the architecture, run the tests, make a change that fits | Same as R1 plus the source tree |

Least experienced reader expected to succeed: R1 who knows Claude Code but not Managed Agents.

## Information architecture

Section A, user guide (R1): 01-10. Section B, developer guide (R2): 11-12.
Section C, reference (R1, R2): 13-15. `docs/README.md` is the navigation page.

## Chunk manifest

| Chunk ID | File | Type | Title | Readers | Depends on | Assets | Status |
|---|---|---|---|---|---|---|---|
| C-000 | README.md | concept | Dream-Memory-Store (front page) | R1, R2 | all | A-001 | planned |
| C-001 | docs/README.md | reference | Documentation index | R1, R2 | none | none | planned |
| C-010 | docs/01-what-is-dream-memory-store.md | concept | What Dream-Memory-Store is | R1 | none | none | planned |
| C-020 | docs/02-mental-model.md | concept | The mental model: stores, sessions, dreams | R1 | C-010 | A-001 | planned |
| C-030 | docs/03-quick-start.md | tutorial | Quick start: your first dream | R1 | C-020 | none | planned |
| C-040 | docs/04-importing-sessions.md | task | Importing sessions from your agents | R1 | C-030 | none | planned |
| C-050 | docs/05-running-dreams.md | task | Running dreams | R1 | C-040 | A-002 | planned |
| C-060 | docs/06-mounting-memory.md | task | Giving your agents the memory | R1 | C-050 | none | planned |
| C-070 | docs/07-history-and-recovery.md | task | History, rollback and redaction | R1 | C-020 | none | planned |
| C-080 | docs/08-privacy-cost-and-isolation.md | concept | Privacy, cost and agent isolation | R1 | C-050 | none | planned |
| C-090 | docs/09-migrating-from-agentic-rag.md | task | Migrating from agentic-rag | R1 | C-040, C-050 | none | planned |
| C-100 | docs/10-troubleshooting.md | troubleshooting | Troubleshooting | R1 | C-050, C-060 | none | planned |
| C-110 | docs/11-architecture.md | concept | Architecture | R2 | C-020 | A-003 | planned |
| C-120 | docs/12-contributing.md | task | Contributing | R2 | C-110 | none | planned |
| C-130 | docs/13-reference-cli.md | reference | CLI reference | R1, R2 | none | none | planned |
| C-140 | docs/14-reference-data-and-python-api.md | reference | Data layout and Python API reference | R2 | C-110 | none | planned |
| C-150 | docs/15-differences-from-managed-agents.md | reference | Differences from Claude Managed Agents | R1, R2 | none | none | planned |

Existing material that stays and is linked, not rewritten: `docs/decisions/0001-direct-file-access-not-mcp.md`,
`docs/specs/DMS-001-dream-memory-store/`.

## Conventions

- Frontmatter: chunk template fields (`id`, `title`, `type`, `doc_id: dms-docs`, `readers`,
  `status`, `version: 0.1.0`, `depends_on`, `assets`, `last_reviewed`, `summary`). The root
  README has no frontmatter (GitHub renders it).
- File naming: as in the manifest; numbered so GitHub lists them in reading order.
- Headings: one H1 equal to the title; H2 for the type's sections.
- Procedures: imperative steps, one action per step, three to five steps per block, each block
  ends with what the reader now sees (command output excerpt where useful).
- Commands: fenced `bash` blocks, `dms ...` as installed via `pip install -e .`; placeholders in
  angle brackets (`<store>`); example store name `team-wiki`; example session source `claude-code`.
- Every factual statement about behavior must match the code at the source commit. Defaults,
  option names and limits are copied from `cli.py`, `dream.py`, `store.py`, `runner.py`.
- Upstream references: link the four Anthropic URLs above when a chapter mirrors upstream
  behavior; never claim upstream behavior the upstream docs do not state.
- Terminology: the glossary is authoritative.
- Prose: `human-prose-drafting` constraints; no marketing tone, no filler.
- Cross-references: relative links (`[Running dreams](05-running-dreams.md)`).
- No deployment-specific data: no company names, hostnames, people or internal facts.

## Review and acceptance

- R1 path: README → 01 → 02 → 03 reaches a completed dream and a mounted store without reading code.
- R2 path: README → 11 → 12 → 14 lets a contributor add a session adapter with a test.
- Every CLI command and option in `cli.py` appears in 13; every limit in 15 or 14.
- No glossary violations; no broken relative links; no internal data (grep check).

## PDF output

Not requested.
