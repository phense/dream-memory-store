"""dms nightly with text:<glob> sources: note files dreamed when new or changed."""

import json
import os
import time

import dream_memory_store.cli as cli
from dream_memory_store.cli import main, split_sources
from dream_memory_store.dream import Dreams
from dream_memory_store.sessions import Sessions, text_files
from dream_memory_store.store import Stores

from test_dream import FakeRunner


def night(home, notes, capsys, *extra):
    code = main(["--home", str(home.home), "nightly", "--store", "ops", "--source",
                 f"text:{notes}/**/*.md", "--exclude-text", "MEMORY.md", *extra])
    return code, json.loads(capsys.readouterr().out)


def test_split_sources_keeps_braces():
    assert split_sources("claude-code, text:~/n/*.{md,txt},codex,") == [
        "claude-code", "text:~/n/*.{md,txt}", "codex"]


def test_text_files_globs_and_excludes(tmp_path):
    (tmp_path / "a").mkdir()
    for name in ("a/x.md", "a/MEMORY.md", "y.txt", "z.pdf", "a/w.md"):
        (tmp_path / name).write_text("n")
    found = text_files([f"{tmp_path}/**/*", f"{tmp_path}/a/*.md"], ["MEMORY.md", "*/w.md"])
    assert [p.name for p in found] == ["x.md", "y.txt"]


def test_nightly_dreams_new_and_changed_notes_once(home, tmp_path, capsys, monkeypatch):
    runner = FakeRunner()
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=runner))
    Stores(home).create("ops")
    notes = tmp_path / "notes"
    (notes / "sub").mkdir(parents=True)
    old = notes / "old.md"
    old.write_text("an old note")
    past = time.time() - 10 * 86400
    os.utime(old, (past, past))
    (notes / "sub" / "new.md").write_text("a new note")
    (notes / "MEMORY.md").write_text("index only")

    # first night: only files changed in the window; the rest count as known
    code, result = night(home, notes, capsys)
    assert code == 0 and result["text"]["files"] == 2 and result["text"]["changed"] == 1
    assert result["sessions"] == 1
    state = json.loads((home.home / "nightly-ops.json").read_text())
    assert set(state["text_files"]) == {str(old.resolve()), str((notes / "sub/new.md").resolve())}

    # nothing changed: nothing to dream
    code, result = night(home, notes, capsys)
    assert result["text"]["changed"] == 0 and result["dreams"] == []

    # an old note changes: it is taken although its mtime is old
    old.write_text("an old note, corrected")
    os.utime(old, (past, past))
    code, result = night(home, notes, capsys)
    assert result["text"]["changed"] == 1 and result["sessions"] == 1
    assert result["text"]["counts"]["created"] == 1  # known on night 1, never imported


def test_failed_night_keeps_notes_for_the_next(home, tmp_path, capsys, monkeypatch):
    Stores(home).create("ops")
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "n.md").write_text("note")
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner(
        fail_on="sesn_")))
    code, result = night(home, notes, capsys)
    assert code == 1
    assert "text_files" not in json.loads((home.home / "nightly-ops.json").read_text())
    # the session exists now (unchanged on re-import) but is taken again
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    code, result = night(home, notes, capsys, "--since", "1h")
    assert code == 0 and result["sessions"] == 1
    assert result["text"]["counts"]["unchanged"] == 1


def test_import_text_returns_unchanged_sessions(home, tmp_path):
    sessions = Sessions(home)
    f = tmp_path / "a.md"
    f.write_text("hello")
    (tmp_path / "empty.md").write_text("  ")
    first = sessions.import_text([f, tmp_path / "empty.md"])
    again = sessions.import_text([f])
    assert first["counts"]["created"] == 1 and first["counts"]["skipped"] == 1
    assert again["sessions"] == first["sessions"] and again["counts"]["unchanged"] == 1


def test_text_sources_never_reach_into_dms_home(home, tmp_path, capsys, monkeypatch):
    """Inbox notes, memory files and session copies under DMS_HOME are never note files."""
    monkeypatch.setattr(cli, "Dreams", lambda paths: Dreams(paths, runner=FakeRunner()))
    store = Stores(home).create("ops")
    Stores(home).create_memory(store["id"], "/page.md", "a memory")
    box = home.home / "inbox" / "ops"
    (box / "done" / "2026-12").mkdir(parents=True)
    (box / "fix.md").write_text("---\naction: correct\ntargets: [page]\nreason: r\n---\nx\n")
    (box / "done" / "2026-12" / "old.md").write_text("filed note")
    (tmp_path / "outside.md").write_text("a note")
    assert str(home.home).startswith(str(tmp_path))
    code = main(["--home", str(home.home), "nightly", "--store", "ops", "--source",
                 f"text:{tmp_path}/**/*.md"])
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["text"]["files"] == 1 and result["sessions"] == 1
    state = json.loads((home.home / "nightly-ops.json").read_text())
    assert list(state["text_files"]) == [str((tmp_path / "outside.md").resolve())]
