# Dream-Memory-Store – notes for agents

- Python ≥ 3.11, stdlib only. Run tests with `python3 -m pytest -q`; they use a fake runner
  and spend no tokens.
- Real dreams call `claude -p` (see `dream_memory_store/runner.py`). Never loosen the
  path-scoped `--allowedTools` rules: a bare `Write` allow rule lets an agent write anywhere.
- `dream_memory_store/prompts/*.md` are Anthropic's cookbook prompts (MIT). Keep them
  byte-identical to upstream; put local adaptations in code (`fill`, task messages).
- Spec, plan, tasks: `docs/specs/DMS-001-dream-memory-store/`. Decisions: `docs/decisions/`.
- Commits: Conventional Commits in English.
