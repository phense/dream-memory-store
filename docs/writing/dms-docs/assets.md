# Asset Manifest: Dream-Memory-Store documentation

- Documentation ID: `dms-docs`
- Rule: diagrams are Mermaid code blocks in the chunk (GitHub renders them); no binary images.

| Asset ID | Kind | Chunk | Purpose (what the reader must see) | Capture or drawing instructions | Alt text | Status |
|---|---|---|---|---|---|---|
| A-001 | diagram | C-000, C-020 | Sessions flow into a dream, the dream reads and writes a store, agents mount the store | Mermaid flowchart LR: sources → session registry → dream (analyzers in groups → organizer) → store (files + versions + git) → mount note → agents | Sessions from several agents feed a dream that improves a memory store, which agents then read as a directory | placeholder |
| A-002 | diagram | C-050 | Order of steps in one dream, including scoped organizer passes | Mermaid sequence: snapshot/clone → inputs copied read-only → per group: analyzers in parallel → sync+commit → (scoped organizer when changed pages ≥ N) → final organizer → stub sweep → protect → tag | A dream runs analyzer groups, commits after each, organizes, then tags the result | placeholder |
| A-003 | diagram | C-110 | Module dependencies | Mermaid graph of modules cli → dream/sessions/store/mount; dream → runner, store, sessions; store → db, gitrepo; sessions → adapters → transcript | The CLI drives dreams, sessions and stores; stores persist to SQLite and git | placeholder |
