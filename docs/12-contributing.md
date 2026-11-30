---
id: C-120
title: Contributing
type: task
doc_id: dms-docs
readers: [R2]
status: drafted
version: 0.1.0
depends_on: [C-110]
assets: []
last_reviewed: unreviewed
summary: Run the tests without spending tokens, follow the project's rules for dependencies, prompts and agent permissions, add a session adapter with a test, and commit in the expected format.
---

# Contributing

## Goal

You run the test suite, make a change that fits the project's rules, add a new session source
with a test as a worked example, and commit it in the format the project uses.

## Before you start

- Python 3.11 or later: `python3 --version` prints `Python 3.11` or higher.
- git on your `PATH`. Several tests create and read store repositories.
- pytest, the only tool the tests need. `python3 -m pip install -e '.[test]'` installs it
  together with the package.
- A clone of the repository. You do not need the Claude Code CLI or a Claude login to run
  the tests.
- For orientation, read [Architecture](11-architecture.md) first.

## Steps

### Run the tests

1. Change into the repository root.
2. Run the suite:

   ```bash
   python3 -m pytest -q
   ```

3. Read the last line of the output.

The suite ends with a line such as `30 passed in 4.30s`. The count grows as tests are added;
any `failed` or `error` in that line means the tree is broken before your change.

The tests spend no tokens. Dream tests pass a fake runner to `Dreams(home,
runner=FakeRunner())` (`tests/test_dream.py`): its analyzers write one memory per transcript
and its organizer merges two memories and leaves a stub, without starting `claude`. The `home`
fixture in `tests/conftest.py` gives every test a fresh data directory under pytest's
temporary path, so the tests never touch your real `DMS_HOME`.

GitHub Actions runs the same suite on every pull request and every push to `main`, with
Python 3.11, 3.12 and 3.13 on Ubuntu (`.github/workflows/tests.yml`). A pull request is
merged only when all three jobs pass.

### Follow the project's rules

Four rules apply to every change. They come from `CLAUDE.md` in the repository root.

- **Standard library only.** `pyproject.toml` declares no dependencies, and the only external
  programs are the Claude Code CLI and git. Solve a task with the standard library; if that
  is impossible, open an issue before adding a dependency.
- **Prompts stay byte-identical to upstream.** The files in `dream_memory_store/prompts/` are
  Anthropic's cookbook prompts under the MIT license in
  `prompts/LICENSE-anthropic-cookbooks`. Never edit them. Put local adaptations in code:
  `fill()` replaces `{mem_dir}` and `{run_preferences}`, `dream.py` replaces
  `/mnt/session/uploads/` with the dream's inputs folder, and the task messages in
  `_analyze_group` and `_organize` carry the rest. To take an upstream update, copy the new
  files over unchanged, check that these placeholders still appear in them, and run the tests.
- **Never loosen the path-scoped `--allowedTools` rules** in `runner.py`. Each allow rule names
  a tool and a directory, such as `Write(//<store>/**)`, and `--permission-mode dontAsk` refuses
  every tool use that matches no rule. A bare `Write` rule would let an agent write anywhere
  on the machine. A new tool for the agents needs its own path-scoped rule.
- **Conventional Commits in English**, with a scope:
  `feat(adapters): add mytool session source`, `fix(store): keep protection after import`,
  `docs(cli): document nightly exit codes`.

The project is released under the MIT license; contributions are accepted under the same
license.

### Add a session adapter: write the module

This example adds a source `mytool` for a tool that writes one JSONL file per session under
`~/.mytool/sessions/`, each line `{"role": "user" | "assistant", "text": …, "time": …}`.

1. Create `dream_memory_store/adapters/mytool.py`:

   ```python
   """MyTool sessions: one JSONL file per session under ~/.mytool/sessions/."""

   from __future__ import annotations

   from pathlib import Path

   from ..transcript import Event, Thread, Transcript
   from ._util import changed_since, iso, jsonl, mtime_iso

   ROOT = Path.home() / ".mytool" / "sessions"


   def discover(since: float | None = None):
       return changed_since(sorted(ROOT.glob("*.jsonl")), since)


   def load(ref: str) -> list[Transcript]:
       path = Path(ref)
       thread = Thread(id="primary", agent="mytool", primary=True)
       first = last = ""
       for ev in jsonl(path):
           stamp = ev.get("time")
           if stamp:
               first = first or iso(stamp)
               last = iso(stamp)
           role, text = ev.get("role"), str(ev.get("text") or "").strip()
           if role == "user" and text:
               thread.events.append(Event("user", text=text))
           elif role == "assistant" and text:
               thread.events.append(Event("agent", text=text))
       t = Transcript(
           source="mytool", external_id=path.stem, agent="mytool", origin=str(path),
           created_at=first or mtime_iso(path), updated_at=last or mtime_iso(path),
           threads=[thread],
       )
       return [] if t.is_empty else [t]
   ```

2. Keep `external_id` stable for the same session across imports. The registry is unique on
   `(source, external_id)`; a stable id makes a re-import update the session in place, while
   a changing one creates a duplicate.
3. Map the tool's records to `Event` kinds: `user`, `agent`, `tool_call` (with `fields` and a
   `ref`), `tool_result` (with the same `ref`), `thread_sent`, `thread_received` or `event`.
   Leave text as it is: `render` cuts long texts and masks secrets for every source.
4. Leave out `discover` (register `None` instead) if the tool has no fixed place on disk, as
   for export files. Users then pass the files as `refs`.

You now have a module whose `load` returns a list with one `Transcript`, or an empty list for
an empty session.

### Add a session adapter: register and test it

1. In `dream_memory_store/adapters/__init__.py`, add `mytool` to the `from . import …` line
   and add an entry to `ADAPTERS`:

   ```python
   Adapter("mytool", "MyTool sessions (~/.mytool/sessions/*.jsonl)",
           mytool.discover, mytool.load),
   ```

2. In `tests/test_adapters.py`, add `mytool` to the adapters import and append a test that
   uses the file's `write_jsonl` helper:

   ```python
   def test_mytool(tmp_path):
       f = write_jsonl(tmp_path / "s1.jsonl", [
           {"role": "user", "text": "Why is the build slow?", "time": "2026-11-01T10:00:00Z"},
           {"role": "assistant", "text": "The cache was cold."},
       ])
       [t] = mytool.load(str(f))
       assert t.external_id == "s1" and t.created_at == "2026-11-01T10:00:00Z"
       text = render(t, "sesn_1")
       assert "USER:\nWhy is the build slow?" in text
       assert "AGENT:\nThe cache was cold." in text
   ```

3. Run `python3 -m pytest -q`.
4. Run `python3 -m dream_memory_store session sources`.

The test run reports one more passed test than before. The sources list contains
`"mytool": "MyTool sessions (~/.mytool/sessions/*.jsonl)"`, and `dms session import --help`
offers `mytool` as a choice; the command line reads its choices from `ADAPTERS`, so `cli.py`
needs no change.

### Commit the change

1. Create a branch: `git switch -c feat/mytool-adapter`.
2. Stage the adapter, the registry and the test:
   `git add dream_memory_store/adapters/mytool.py dream_memory_store/adapters/__init__.py tests/test_adapters.py`.
3. Commit: `git commit -m "feat(adapters): add mytool session source"`.
4. Push the branch and open a pull request.

`git log -1 --format=%s` prints `feat(adapters): add mytool session source`.

## Check that it worked

- `python3 -m pytest -q` passes with your new test included.
- `git diff` against the main branch shows no change in `dream_memory_store/prompts/` and no
  new allow rule without a directory in `runner.py`.
- For an adapter, `dms session import mytool <file>` prints `"created": 1` for a sample file
  and, run a second time, `"unchanged": 1`.

If a dream test fails after a pipeline change, read the assertion: the tests check the report
fields, the actors of the recorded versions and the git commits of each step (`tests/test_dream.py`,
`tests/test_git.py`). A real dream with `dms dream create --wait` is a useful last check of a
pipeline change, but it calls the model and spends tokens on your Claude account.

Where the parts live and why: [Architecture](11-architecture.md). Every class and signature:
[Data layout and Python API reference](14-reference-data-and-python-api.md).
