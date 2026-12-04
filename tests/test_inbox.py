"""Store inboxes, removal and correction notes, and standing store rules (fake runner, no tokens)."""

import json
import os
import re
from pathlib import Path

import pytest

from dream_memory_store import inbox as inbox_mod
from dream_memory_store.cli import main as cli_main
from dream_memory_store.dream import DreamOptions, Dreams
from dream_memory_store.inbox import Inbox, parse_note
from dream_memory_store.runner import AgentResult
from dream_memory_store.sessions import Sessions
from dream_memory_store.store import Stores


class Runner:
    """Analyzers append the transcript's first line to /notes.md, or edit a correction's targets;
    the organizer changes nothing. Every call is recorded."""

    def __init__(self, stray_page: bool = False):
        self.calls = []
        self.stray_page = stray_page

    def __call__(self, *, system_prompt, message, cwd, model, write_dirs, read_dirs, **kw):
        self.calls.append({"system": system_prompt, "message": message})
        mem = Path(write_dirs[0])
        m = re.search(r"Your assigned transcript file: (\S+)", message)
        if m:
            text = Path(m.group(1)).read_text()
            if "action: correct" in text:
                target = mem / "money.md"
                target.write_text(target.read_text().replace("SECRET-AMOUNT", "an amount"))
                if self.stray_page:
                    (mem / "stray.md").write_text("not asked for")
            else:
                with open(mem / "notes.md", "a") as f:
                    f.write("noted\n")
            return AgentResult(True, '{"summary": "ok"}', models=["claude-sonnet-5-5"])
        return AgentResult(True, '{"index_entries": 1, "changes": []}',
                           models=["claude-sonnet-5-5"])

    def analyzer_systems(self):
        return [c["system"] for c in self.calls if "Your assigned transcript" in c["message"]]

    def organizer_systems(self):
        return [c["system"] for c in self.calls if "Your assigned transcript" not in c["message"]]


@pytest.fixture
def world(home):
    stores = Stores(home)
    store = stores.create("general", "general knowledge")
    stores.create_memory(store["id"], "/_index.md",
                         "# Memory index\n- [[old-fact]] — a stale page\n"
                         "[[money]] — budget notes\n[[keep]] — stays\n")
    stores.create_memory(store["id"], "/old-fact.md", "---\nname: old-fact\n---\nstale\n")
    stores.create_memory(store["id"], "/money.md", "budget is SECRET-AMOUNT per month\n")
    stores.create_memory(store["id"], "/keep.md", "see [[old-fact]] for history\n")
    box = home.home / "inbox" / "general"
    box.mkdir(parents=True)
    return stores, store, box


def note(box: Path, name: str, text: str) -> Path:
    path = box / name
    path.write_text(text)
    return path


def paths_of(stores, store):
    return sorted(m["path"] for m in stores.list_memories(store["id"]))


# --- parsing --------------------------------------------------------------------------------

def test_plain_notes_without_action_stay_ordinary_notes(tmp_path):
    a = note(tmp_path, "a.md", "# Code repos moved\n\nREPLACE the old path.\n")
    b = note(tmp_path, "b.md", "---\nname: salvage\ndescription: x\n---\nbody\n")
    assert parse_note(a).action == "note" and parse_note(a).errors == []
    assert parse_note(b).action == "note" and parse_note(b).errors == []


def test_removal_note_parses_inline_and_block_lists(tmp_path):
    a = note(tmp_path, "a.md", "---\naction: remove\ntargets: [old-fact, /x/y.md]\n"
                               "reason: superseded\n---\n")
    b = note(tmp_path, "b.md", "---\naction: Remove\ntargets:\n  - \"[[old-fact]]\"\n"
                               "  - x/y\nreason: superseded\n---\nwhy\n")
    for n in (parse_note(a), parse_note(b)):
        assert n.action == "remove" and n.errors == []
        assert n.targets == ["/old-fact.md", "/x/y.md"] and n.reason == "superseded"


@pytest.mark.parametrize("front, error", [
    ("action: remove\ntargets: [a]\n", "reason"),
    ("action: remove\nreason: r\n", "targets"),
    ("action: delete\ntargets: [a]\nreason: r\n", "action"),
    ("action: remove\ntargets: [../../etc/passwd]\nreason: r\n", "outside"),
    ("action: correct\ntargets: [_index.md]\nreason: r\n", "special"),
    ("action: correct\ntargets: [sub/_pinned]\nreason: r\n", "special"),
])
def test_invalid_action_notes_report_an_error(tmp_path, front, error):
    n = parse_note(note(tmp_path, "n.md", f"---\n{front}---\nbody\n"))
    assert n.errors and any(error in e for e in n.errors), n.errors


# --- removal --------------------------------------------------------------------------------

def test_removal_deletes_cleans_index_and_records_without_agents(home, world):
    stores, store, box = world
    note(box, "rm.md", "---\naction: remove\ntargets: [old-fact]\nreason: superseded by X\n---\n")
    runner = Runner()
    ok = Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert ok
    assert runner.calls == []  # deterministic: no model involved
    assert paths_of(stores, store) == ["/_index.md", "/keep.md", "/money.md"]
    index = stores.retrieve(store["id"], path="/_index.md")["content"]
    assert "old-fact" not in index and "[[money]]" in index and "[[keep]]" in index
    assert not (box / "rm.md").exists()
    done = list((box / "done").rglob("rm.md"))
    assert len(done) == 1
    result = json.loads(done[0].with_name("rm.md.result.json").read_text())
    assert result["status"] == "applied" and result["reason"] == "superseded by X"
    assert [r["path"] for r in result["removed"] if r["status"] == "removed"] == ["/old-fact.md"]
    assert result["dangling_links"] == ["/keep.md"]
    assert result["index_lines_removed"] == 1
    tag = result["restore_point"]
    assert tag.startswith("pre-inbox/")
    repo = stores.repo(store)
    assert repo.git("tag", "--list", tag).stdout.decode().strip() == tag
    # the removed text is still in history at the restore point, and the reason is in the log
    assert "stale" in repo.git("show", f"{tag}:old-fact.md").stdout.decode()
    assert "superseded by X" in repo.git("log", "-3", "--format=%B").stdout.decode()
    log = (home.records / "inbox-actions.jsonl").read_text().splitlines()
    assert json.loads(log[-1])["note"] == "rm.md"


def test_removal_of_an_unknown_target_is_rejected_and_changes_nothing(home, world):
    stores, store, box = world
    note(box, "typo.md", "---\naction: remove\ntargets: [old-fakt]\nreason: r\n---\n")
    before = paths_of(stores, store)
    ok = Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    assert not ok
    assert paths_of(stores, store) == before
    assert (box / "rejected" / "typo.md").exists()
    result = json.loads((box / "rejected" / "typo.md.result.json").read_text())
    assert result["status"] == "rejected" and "old-fakt" in " ".join(result["errors"])


def test_removal_of_an_already_removed_file_is_not_an_error(home, world):
    stores, store, box = world
    mem = stores.retrieve(store["id"], path="/old-fact.md")
    stores.delete_memory(store["id"], mem["id"])
    note(box, "again.md", "---\naction: remove\ntargets: [old-fact]\nreason: r\n---\n")
    assert Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    result = json.loads(next((box / "done").rglob("again.md.result.json")).read_text())
    assert result["removed"] == [{"path": "/old-fact.md", "status": "already_absent"}]


# --- correction -----------------------------------------------------------------------------

def test_correction_is_dreamed_alone_without_organizer_and_checked(home, world):
    stores, store, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\n"
                        "Drop the monthly amount, keep the budgeting process.\n")
    runner = Runner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert "SECRET-AMOUNT" not in stores.retrieve(store["id"], path="/money.md")["content"]
    assert len(runner.analyzer_systems()) == 1 and runner.organizer_systems() == []
    assert "correction request" in runner.analyzer_systems()[0]
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "applied" and result["changed"] == ["/money.md"]
    assert result["out_of_scope"] == []


def test_correction_flags_changes_outside_its_targets(home, world):
    stores, store, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nx\n")
    Inbox(home, runner=Runner(stray_page=True), progress=lambda m: None).run_store("general")
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["out_of_scope"] == ["/stray.md"]


# --- plain notes and instructions -----------------------------------------------------------

def test_plain_notes_use_the_store_inbox_instructions(home, world):
    stores, store, box = world
    (home.home / "instructions").mkdir()
    (home.home / "instructions" / "general.inbox.md").write_text("GENERAL-INBOX-RULE")
    note(box, "n1.md", "# A fact\nsome fact\n")
    note(box, "_draft.md", "not a note yet")
    runner = Runner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    systems = runner.analyzer_systems()
    assert len(systems) == 1
    assert "GENERAL-INBOX-RULE" in systems[0] and "not agent sessions" in systems[0]
    assert "YouTube" not in systems[0]  # no Trading text for other stores
    assert list((box / "done").rglob("n1.md")) and (box / "_draft.md").exists()


def test_store_without_inbox_instruction_file_gets_the_generic_text(home, world):
    _, _, box = world
    note(box, "n1.md", "fact\n")
    runner = Runner()
    Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert "not agent sessions" in runner.analyzer_systems()[0]


def test_dry_run_plans_without_importing_moving_or_dreaming(home, world):
    stores, store, box = world
    note(box, "n1.md", "fact\n")
    note(box, "rm.md", "---\naction: remove\ntargets: [old-fact]\nreason: r\n---\n")
    note(box, "bad.md", "---\naction: remove\ntargets: [nope]\nreason: r\n---\n")
    runner = Runner()
    before = paths_of(stores, store)
    plan = Inbox(home, runner=runner, progress=lambda m: None).plan_store("general")
    assert runner.calls == [] and paths_of(stores, store) == before
    assert Sessions(home).list() == []
    assert sorted(p.name for p in box.iterdir()) == ["bad.md", "n1.md", "rm.md"]
    kinds = {n["note"]: (n["action"], n["status"]) for n in plan["notes"]}
    assert kinds == {"n1.md": ("note", "to_dream"), "rm.md": ("remove", "ready"),
                     "bad.md": ("remove", "rejected")}


def test_kill_switch_leaves_action_notes_untouched(home, world, monkeypatch):
    stores, store, box = world
    monkeypatch.setenv("DMS_INBOX_ACTIONS_DISABLED", "1")
    note(box, "rm.md", "---\naction: remove\ntargets: [old-fact]\nreason: r\n---\n")
    note(box, "n1.md", "fact\n")
    assert Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    assert (box / "rm.md").exists() and "/old-fact.md" in paths_of(stores, store)
    assert not (box / "n1.md").exists()  # plain notes still go in


def test_cli_inbox_plan_prints_json(home, world, capsys):
    _, _, box = world
    note(box, "n1.md", "fact\n")
    assert cli_main(["--home", str(home.home), "inbox", "plan", "general"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["general"]["notes"][0]["note"] == "n1.md"


def test_main_runs_every_inbox_folder_and_returns_status(home, world, monkeypatch):
    _, _, box = world
    note(box, "typo.md", "---\naction: remove\ntargets: [nope]\nreason: r\n---\n")
    monkeypatch.setattr(inbox_mod, "run_agent", Runner())
    assert inbox_mod.main([], paths=home) == 1
    assert inbox_mod.main([], paths=home) == 0  # the rejected note moved out of the way


def test_main_takes_store_names_on_both_sides_of_a_flag(home, world, monkeypatch, capsys):
    stores, _, box = world
    stores.create("other", "")
    (box.parent / "other").mkdir()
    note(box, "n1.md", "fact\n")
    monkeypatch.setattr(inbox_mod, "run_agent", Runner())
    assert inbox_mod.main(["general", "--dry-run", "other"], paths=home) == 0
    assert sorted(json.loads(capsys.readouterr().out)) == ["general", "other"]


# --- standing store rules -------------------------------------------------------------------

def test_store_rules_reach_analyzers_and_organizer_of_every_dream(home, world):
    stores, store, _ = world
    (home.home / "instructions").mkdir()
    (home.home / "instructions" / "general.md").write_text("NO-HEALTH-VALUES")
    f = home.home / "s.md"
    f.write_text("a session")
    sid = Sessions(home).import_source("text", [str(f)])["sessions"]
    runner = Runner()
    dreams = Dreams(home, runner=runner)
    d = dreams.create(store["id"], sid, instructions="RUN-PREF",
                      options=DreamOptions(in_place=True))
    d = dreams.run(d["id"], progress=lambda m: None)
    assert d["status"] == "completed"
    for system in runner.analyzer_systems() + runner.organizer_systems():
        assert "<store_rules>\nNO-HEALTH-VALUES\n</store_rules>" in system
        assert system.index("NO-HEALTH-VALUES") < system.index("RUN-PREF")
    assert d["report"]["store_rules"]["file"].endswith("instructions/general.md")


def test_store_rules_follow_a_clone_to_its_source(home, world):
    stores, store, _ = world
    (home.home / "instructions").mkdir()
    (home.home / "instructions" / "general.md").write_text("NO-HEALTH-VALUES")
    f = home.home / "s.md"
    f.write_text("a session")
    sid = Sessions(home).import_source("text", [str(f)])["sessions"]
    runner = Runner()
    dreams = Dreams(home, runner=runner)
    d = dreams.run(dreams.create(store["id"], sid)["id"], progress=lambda m: None)
    assert d["outputs"][0]["memory_store_id"] != store["id"]
    assert all("NO-HEALTH-VALUES" in s for s in runner.analyzer_systems())


def test_no_rules_file_leaves_prompts_as_before(home, world):
    stores, store, _ = world
    f = home.home / "s.md"
    f.write_text("a session")
    sid = Sessions(home).import_source("text", [str(f)])["sessions"]
    runner = Runner()
    dreams = Dreams(home, runner=runner)
    d = dreams.run(dreams.create(store["id"], sid, options=DreamOptions(in_place=True))["id"],
                   progress=lambda m: None)
    assert "store_rules" not in runner.analyzer_systems()[0]
    assert "store_rules" not in d["report"]


# --- repair: undo steps that work on a protected store, per-note correction scope ----------

def test_removal_undo_steps_work_on_a_protected_store(home, world):
    stores, store, box = world
    stores.protect(store["id"], writable=False)
    note(box, "rm.md", "---\naction: remove\ntargets: [old-fact]\nreason: superseded\n---\n")
    assert Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    assert stores.is_protected(store["id"])  # the removal restored the protection
    result = json.loads(next((box / "done").rglob("rm.md.result.json")).read_text())
    steps = result["undo_steps"]
    assert steps[0] == "dms store protect general --writable"
    assert steps[-1] == "dms store protect general"
    assert result["undo"] == " && ".join(steps)
    for step in steps:  # follow the recorded steps literally, with the file filled in
        argv = step.replace("<file>", "old-fact.md").split()[1:]
        assert cli_main(["--home", str(home.home), *argv]) == 0, step
    assert "stale" in stores.retrieve(store["id"], path="/old-fact.md")["content"]
    assert stores.is_protected(store["id"])


def test_removal_undo_steps_skip_protection_on_a_writable_store(home, world):
    stores, store, box = world
    note(box, "rm.md", "---\naction: remove\ntargets: [old-fact]\nreason: superseded\n---\n")
    assert Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    result = json.loads(next((box / "done").rglob("rm.md.result.json")).read_text())
    assert not any("protect" in s for s in result["undo_steps"])


class EditingRunner(Runner):
    """A correction analyzer edits every file its note names on an ``EDIT <file>`` line."""

    def __call__(self, *, system_prompt, message, cwd, model, write_dirs, read_dirs, **kw):
        m = re.search(r"Your assigned transcript file: (\S+)", message)
        if not m:
            return super().__call__(system_prompt=system_prompt, message=message, cwd=cwd,
                                    model=model, write_dirs=write_dirs, read_dirs=read_dirs)
        self.calls.append({"system": system_prompt, "message": message})
        mem = Path(write_dirs[0])
        for name in re.findall(r"^EDIT (\S+)$", Path(m.group(1)).read_text(), re.M):
            with open(mem / name, "a") as f:
                f.write("edited\n")
        return AgentResult(True, '{"summary": "ok"}', models=["claude-sonnet-5-5"])


def test_each_correction_note_is_checked_against_its_own_targets(home, world):
    stores, store, box = world
    note(box, "a.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\n"
                      "EDIT money.md\nEDIT keep.md\n")
    note(box, "b.md", "---\naction: correct\ntargets: [keep]\nreason: privacy\n---\n"
                      "EDIT keep.md\n")
    runner = EditingRunner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert len(runner.analyzer_systems()) == 2 and runner.organizer_systems() == []
    a = json.loads(next((box / "done").rglob("a.md.result.json")).read_text())
    b = json.loads(next((box / "done").rglob("b.md.result.json")).read_text())
    assert a["dream"] != b["dream"]
    assert a["changed"] == ["/keep.md", "/money.md"] and a["out_of_scope"] == ["/keep.md"]
    assert b["changed"] == ["/keep.md"] and b["out_of_scope"] == []


# --- reused note names ----------------------------------------------------------------------

def done_files(box: Path) -> list[str]:
    return sorted(p.name for p in (box / "done").rglob("*") if p.is_file())


def test_a_correction_note_reusing_a_done_name_is_dreamed_and_filed_apart(home, world):
    stores, store, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\n"
                        "EDIT money.md\n")
    first = EditingRunner()
    assert Inbox(home, runner=first, progress=lambda m: None).run_store("general")
    note(box, "fix.md", "---\naction: correct\ntargets: [keep]\nreason: privacy\n---\n"
                        "EDIT keep.md\n")
    second = EditingRunner()
    assert Inbox(home, runner=second, progress=lambda m: None).run_store("general")
    assert len(second.analyzer_systems()) == 1  # the new note was dreamed
    assert not list(box.glob("*.md"))
    assert done_files(box) == ["fix-2.md", "fix-2.md.result.json", "fix.md",
                               "fix.md.result.json"]
    old = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    new = json.loads(next((box / "done").rglob("fix-2.md.result.json")).read_text())
    assert old["targets"] == ["/money.md"] and old["changed"] == ["/money.md"]
    assert new["targets"] == ["/keep.md"] and new["status"] == "applied"
    assert new["dream"] and new["dream"] != old["dream"]
    assert new["changed"] == ["/keep.md"] and new["out_of_scope"] == []
    assert new["note"] == "fix.md" and new["filed_as"].endswith("/fix-2.md")
    assert "edited" in stores.retrieve(store["id"], path="/keep.md")["content"]


def test_a_plain_note_reusing_a_done_name_is_dreamed_again(home, world):
    _, _, box = world
    note(box, "n1.md", "first fact\n")
    Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    note(box, "n1.md", "second fact\n")
    plan = Inbox(home, runner=Runner(), progress=lambda m: None).plan_store("general")
    assert [n["status"] for n in plan["notes"]] == ["to_dream"]
    runner = Runner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert len(runner.analyzer_systems()) == 1
    assert done_files(box) == ["n1-2.md", "n1.md"]


def test_a_dreamed_but_unfiled_note_is_filed_without_a_second_dream(home, world, monkeypatch):
    _, _, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nx\n")

    def crash(*a, **kw):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(Inbox, "_file_away", crash)
        with pytest.raises(OSError):
            Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    assert (box / "fix.md").exists()
    plan = Inbox(home, runner=Runner(), progress=lambda m: None).plan_store("general")
    assert [n["status"] for n in plan["notes"]] == ["dreamed, to move"]
    runner = Runner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert runner.calls == []
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "applied" and result["dream"]
    assert result["changed"] == ["/money.md"]


def resend_with_old_mtime(box: Path, name: str, text: str, stat) -> Path:
    path = note(box, name, text)
    os.utime(path, (stat.st_atime, stat.st_mtime))  # as cp -p or rsync -t would leave it
    return path


FIX = "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nEDIT money.md\n"


def test_an_identical_note_sent_again_after_filing_is_dreamed_again(home, world):
    _, _, box = world
    stat = note(box, "fix.md", FIX).stat()
    first = EditingRunner()
    assert Inbox(home, runner=first, progress=lambda m: None).run_store("general")
    resend_with_old_mtime(box, "fix.md", FIX, stat)
    plan = Inbox(home, runner=Runner(), progress=lambda m: None).plan_store("general")
    assert [n["status"] for n in plan["notes"]] == ["to_dream"]
    second = EditingRunner()
    assert Inbox(home, runner=second, progress=lambda m: None).run_store("general")
    assert len(second.analyzer_systems()) == 1
    old = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    new = json.loads(next((box / "done").rglob("fix-2.md.result.json")).read_text())
    assert new["status"] == "applied" and new["dream"] and new["dream"] != old["dream"]
    assert new["session"] and new["session"] != old["session"]


def test_an_identical_resend_of_a_note_filed_before_sessions_were_released_is_dreamed(
        home, world):
    """Sessions of notes filed by earlier versions keep the note's key; a filed copy with the
    same bytes in done/ shows that the note in the inbox is a new one."""
    _, _, box = world
    stat = note(box, "fix.md", FIX).stat()
    assert Inbox(home, runner=EditingRunner(), progress=lambda m: None).run_store("general")
    inbox = Inbox(home, runner=Runner(), progress=lambda m: None)
    key = inbox._key(box / "fix.md")
    inbox.sessions.db.execute("update sessions set external_id=? where external_id like ?",
                              (key, key + "~%"))  # as an earlier version left it
    resend_with_old_mtime(box, "fix.md", FIX, stat)
    plan = Inbox(home, runner=Runner(), progress=lambda m: None).plan_store("general")
    assert [n["status"] for n in plan["notes"]] == ["to_dream"]
    second = EditingRunner()
    assert Inbox(home, runner=second, progress=lambda m: None).run_store("general")
    assert len(second.analyzer_systems()) == 1
    new = json.loads(next((box / "done").rglob("fix-2.md.result.json")).read_text())
    assert new["status"] == "applied"


def test_an_identical_resend_left_unfiled_by_a_stopped_run_is_not_dreamed_twice(
        home, world, monkeypatch):
    _, _, box = world
    stat = note(box, "fix.md", FIX).stat()
    assert Inbox(home, runner=EditingRunner(), progress=lambda m: None).run_store("general")
    resend_with_old_mtime(box, "fix.md", FIX, stat)

    def crash(*a, **kw):
        raise OSError("disk full")

    second = EditingRunner()
    with monkeypatch.context() as m:
        m.setattr(Inbox, "_file_away", crash)
        with pytest.raises(OSError):
            Inbox(home, runner=second, progress=lambda m: None).run_store("general")
    assert len(second.analyzer_systems()) == 1 and (box / "fix.md").exists()
    inbox = Inbox(home, runner=Runner(), progress=lambda m: None)
    sid = inbox._session_id(box / "fix.md")
    inbox.sessions.db.execute(  # a real dream takes minutes after the first note was filed
        "update sessions set imported_at='2999-01-01T00:00:00Z' where id=?", (sid,))
    plan = inbox.plan_store("general")
    assert [n["status"] for n in plan["notes"]] == ["dreamed, to move"]
    third = Runner()
    assert Inbox(home, runner=third, progress=lambda m: None).run_store("general")
    assert third.calls == []
    new = json.loads(next((box / "done").rglob("fix-2.md.result.json")).read_text())
    assert new["status"] == "applied" and new["session"] == sid


# --- fixed files ----------------------------------------------------------------------------

def preload(home, *specs):
    (home.home / "mounts.json").write_text(json.dumps({"default": list(specs)}))


@pytest.mark.parametrize("action, target", [("remove", "keep"), ("correct", "money")])
def test_action_notes_on_a_preloaded_file_are_rejected(home, world, action, target):
    stores, store, box = world
    preload(home, f"general:read_only:/{target}.md")
    note(box, "n.md", f"---\naction: {action}\ntargets: [{target}]\nreason: r\n---\nx\n")
    before = {p: stores.retrieve(store["id"], path=p)["content"]
              for p in paths_of(stores, store)}
    plan = Inbox(home, runner=Runner(), progress=lambda m: None).plan_store("general")
    assert plan["notes"][0]["status"] == "rejected"
    assert "fixed file" in plan["notes"][0]["errors"][0]
    runner = Runner()
    assert not Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert runner.calls == []
    assert {p: stores.retrieve(store["id"], path=p)["content"]
            for p in paths_of(stores, store)} == before
    result = json.loads((box / "rejected" / "n.md.result.json").read_text())
    assert result["status"] == "rejected" and f"/{target}.md" in result["errors"][0]


def test_action_notes_on_a_protect_path_are_rejected_and_dreams_get_it(home, world):
    stores, store, box = world
    note(box, "rm.md", "---\naction: remove\ntargets: [keep]\nreason: r\n---\n")
    note(box, "n1.md", "fact\n")
    inbox = Inbox(home, runner=Runner(), progress=lambda m: None, protect=["/keep.md"])
    assert not inbox.run_store("general")
    assert "/keep.md" in paths_of(stores, store) and (box / "rejected" / "rm.md").exists()
    assert Dreams(home).list()[0]["options"]["protect"] == ["/keep.md"]


def test_a_correction_that_changes_none_of_its_targets_is_not_applied(home, world):
    _, _, box = world
    # the fake analyzer edits /money.md whatever the note names
    note(box, "fix.md", "---\naction: correct\ntargets: [keep]\nreason: r\n---\nx\n")
    assert not Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "not_applied" and result["changed"] == ["/money.md"]


def test_a_correction_undone_as_a_fixed_file_is_not_applied(home, world, monkeypatch):
    """A route added after the check: the dream restores the target, the record says so."""
    stores, store, box = world
    preload(home, "general:read_only:/money.md")
    monkeypatch.setattr(inbox_mod, "preloaded_paths", lambda *a: [])
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: r\n---\nx\n")
    assert not Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    assert "SECRET-AMOUNT" in stores.retrieve(store["id"], path="/money.md")["content"]
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "not_applied" and result["restored"] == ["/money.md"]


# --- stale dreams of a killed inbox run -----------------------------------------------------

DEAD_PID = 999_999_999


class Killed(BaseException):
    """A hard stop (SIGKILL, power loss): no status is written, the dream stays running."""


def kill_run(home, monkeypatch, at: str, runner) -> str:
    def die(*a, **kw):
        raise Killed()

    with monkeypatch.context() as m:
        m.setattr(Dreams, at, die)
        with pytest.raises(Killed):
            Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    dreams = Dreams(home)
    (stale,) = [d for d in dreams.list() if d["status"] == "running"]
    dreams._set(stale["id"], pid=DEAD_PID)
    return stale["id"]


def test_a_killed_plain_note_run_is_recovered_not_dreamed_twice(home, world, monkeypatch):
    stores, store, box = world
    note(box, "n1.md", "fact\n")
    first = Runner()
    stale = kill_run(home, monkeypatch, "_organize", first)
    assert len(first.analyzer_systems()) == 1 and (box / "n1.md").exists()
    other = stores.create("other", "")
    theirs = Dreams(home).create(other["id"], [Dreams(home).get(stale)["inputs"][1]
                                               ["session_ids"][0]],
                                 options=DreamOptions(in_place=True))
    Dreams(home)._set(theirs["id"], status="running", pid=DEAD_PID,
                      outputs=[{"type": "memory_store", "memory_store_id": other["id"]}])
    runner = Runner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert runner.analyzer_systems() == [] and len(runner.organizer_systems()) == 1
    assert stores.retrieve(store["id"], path="/notes.md")["content"] == "noted\n"
    assert Dreams(home).get(stale)["status"] == "canceled"
    assert list((box / "done").rglob("n1.md"))
    # the stale dream of another store is left for that store's own run
    assert Dreams(home).get(theirs["id"])["status"] == "running"
    assert [d["id"] for d in Dreams(home).stale()] == [theirs["id"]]


def test_a_killed_correction_is_filed_unverified_without_organizer(home, world, monkeypatch):
    stores, store, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nx\n")
    stale = kill_run(home, monkeypatch, "_sweep_stubs", Runner())
    # an unrelated later dream changes the store before the inbox runs again
    f = home.home / "later.md"
    f.write_text("later session")
    sid = Sessions(home).import_source("text", [str(f)])["sessions"][0]
    later = Dreams(home, runner=Runner())
    Dreams(home)._set(stale, status="canceled", pid=None)  # as nightly's recovery leaves it
    d = later.create(store["id"], [sid], options=DreamOptions(in_place=True))
    assert later.run(d["id"], progress=lambda m: None)["status"] == "completed"
    messages = []
    runner = Runner()
    assert Inbox(home, runner=runner, progress=messages.append).run_store("general")
    assert runner.calls == []
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "applied_unverified" and result["dream"] == stale
    assert result["restore_point"] == f"pre-dream/{stale}" and result["changed"] is None
    assert any("applied_unverified" in m or "did not complete" in m for m in messages)


def test_a_killed_correction_run_is_not_resumed_by_the_next_inbox_run(home, world,
                                                                     monkeypatch):
    _, _, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nx\n")
    stale = kill_run(home, monkeypatch, "_sweep_stubs", Runner())
    runner = Runner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert runner.calls == [] and Dreams(home).get(stale)["status"] == "canceled"
    assert len(Dreams(home).list()) == 1
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "applied_unverified"


class EditThenDie(Runner):
    """A correction analyzer edits its target, then the run is killed (no group recorded)."""

    def __call__(self, **kw):
        res = super().__call__(**kw)
        if "Your assigned transcript" in kw["message"]:
            raise Killed()
        return res


@pytest.mark.parametrize("killed_earlier", [True, False])  # False: within the same second
def test_a_correction_applied_by_a_killed_run_is_not_reported_not_applied(home, world,
                                                                          killed_earlier):
    stores, store, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nx\n")
    with pytest.raises(Killed):
        Inbox(home, runner=EditThenDie(), progress=lambda m: None).run_store("general")
    dreams = Dreams(home)
    (stale,) = [d for d in dreams.list() if d["status"] == "running"]
    dreams._set(stale["id"], pid=DEAD_PID)
    if killed_earlier:
        dreams._set(stale["id"], created_at="2026-01-01T00:00:00Z")
    messages = []
    assert Inbox(home, runner=Runner(), progress=messages.append).run_store("general")
    assert "SECRET-AMOUNT" not in stores.retrieve(store["id"], path="/money.md")["content"]
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "applied_unverified"
    assert result["restore_point"] == f"pre-dream/{stale['id']}"
    assert result["earlier_dreams"] == [stale["id"]]
    assert not any("NOT APPLIED" in m for m in messages)


def test_a_correction_that_failed_in_this_run_is_diffed_not_unverified(home, world,
                                                                      monkeypatch):
    stores, store, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nx\n")

    def broken(*a, **kw):
        raise RuntimeError("sweep failed")

    monkeypatch.setattr(Dreams, "_sweep_stubs", broken)
    assert not Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    (dream,) = Dreams(home).list()
    assert dream["status"] == "failed" and dream["report"]["groups"]
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "applied" and result["changed"] == ["/money.md"]
    assert result["restore_point"] == f"pre-dream/{dream['id']}"


def test_the_kill_switch_holds_a_stale_correction_dream(home, world, monkeypatch):
    stores, store, box = world
    note(box, "fix.md", "---\naction: correct\ntargets: [money]\nreason: privacy\n---\nx\n")
    stale = kill_run(home, monkeypatch, "_analyze_group", Runner())
    (box.parent / ".actions-disabled").write_text("")
    runner, messages = Runner(), []
    Inbox(home, runner=runner, progress=messages.append).run_store("general")
    assert runner.calls == []
    assert "SECRET-AMOUNT" in stores.retrieve(store["id"], path="/money.md")["content"]
    assert (box / "fix.md").exists()
    assert Dreams(home).get(stale)["status"] == "canceled"
    assert [d["id"] for d in Dreams(home).list()] == [stale]  # nothing resumed
    assert any("not resumed" in m and stale in m for m in messages)
    # with the switch off again, the note is dreamed and applied
    (box.parent / ".actions-disabled").unlink()
    assert Inbox(home, runner=Runner(), progress=lambda m: None).run_store("general")
    assert "SECRET-AMOUNT" not in stores.retrieve(store["id"], path="/money.md")["content"]
    result = json.loads(next((box / "done").rglob("fix.md.result.json")).read_text())
    assert result["status"] == "applied" and result["changed"] == ["/money.md"]


def test_the_kill_switch_still_resumes_a_stale_plain_note_dream(home, world, monkeypatch):
    stores, store, box = world
    note(box, "n1.md", "fact\n")
    stale = kill_run(home, monkeypatch, "_organize", Runner())
    monkeypatch.setenv("DMS_INBOX_ACTIONS_DISABLED", "1")
    runner = Runner()
    assert Inbox(home, runner=runner, progress=lambda m: None).run_store("general")
    assert len(runner.organizer_systems()) == 1
    assert Dreams(home).get(stale)["status"] == "canceled"


# --- cost limit and protect paths for the whole inbox run -----------------------------------

class CostlyRunner(EditingRunner):
    """Every agent reports one US dollar."""

    def __call__(self, **kw):
        res = super().__call__(**kw)
        res.cost_usd = 1.0
        return res


def two_corrections(box):
    note(box, "a.md", "---\naction: correct\ntargets: [money]\nreason: r\n---\nEDIT money.md\n")
    note(box, "b.md", "---\naction: correct\ntargets: [keep]\nreason: r\n---\nEDIT keep.md\n")


def test_max_cost_is_one_budget_for_the_whole_inbox_run(home, world):
    _, _, box = world
    two_corrections(box)
    runner = CostlyRunner()
    messages = []
    inbox = Inbox(home, runner=runner, progress=messages.append, max_cost=0.5)
    assert not inbox.run_store("general")
    assert len(runner.analyzer_systems()) == 1  # the budget was spent after the first note
    (dream,) = Dreams(home).list()
    assert dream["options"]["max_cost_usd"] == 0.5
    assert list((box / "done").rglob("a.md")) and (box / "b.md").exists()
    assert any("cost limit" in m for m in messages)


class CheapRunner(EditingRunner):
    """Every agent reports 40 cents; the organizer is recorded too."""

    def __call__(self, **kw):
        res = super().__call__(**kw)
        res.cost_usd = 0.4
        return res


def test_max_cost_passes_what_is_left_to_each_later_dream(home, world):
    _, _, box = world
    two_corrections(box)
    note(box, "n1.md", "EDIT notes.md\n")
    runner = CheapRunner()
    inbox = Inbox(home, runner=runner, progress=lambda m: None, max_cost=1.0)
    assert not inbox.run_store("general")
    plain = next(d for d in Dreams(home).list() if d["options"]["final_organize"])
    assert plain["options"]["max_cost_usd"] == pytest.approx(0.2)
    assert plain["status"] == "failed" and plain["error"]["type"] == "cost_limit"
    assert len(runner.analyzer_systems()) == 3 and runner.organizer_systems() == []


def test_inbox_run_cli_and_main_take_max_cost_and_protect(home, world, monkeypatch, capsys):
    stores, store, box = world
    monkeypatch.setattr(inbox_mod, "run_agent", CostlyRunner())
    two_corrections(box)
    note(box, "rm.md", "---\naction: remove\ntargets: [old-fact]\nreason: r\n---\n")
    base = ["--home", str(home.home), "inbox"]
    assert cli_main(base + ["plan", "general", "--protect", "old-fact.md"]) == 0
    plan = json.loads(capsys.readouterr().out)["general"]
    assert {n["note"]: n["status"] for n in plan["notes"]}["rm.md"] == "rejected"
    assert cli_main(base + ["run", "general", "--max-cost", "0.5", "--protect",
                            "old-fact.md"]) == 1
    assert "/old-fact.md" in paths_of(stores, store) and (box / "rejected" / "rm.md").exists()
    (dream,) = Dreams(home).list()
    assert dream["options"]["max_cost_usd"] == 0.5
    assert dream["options"]["protect"] == ["/old-fact.md"]
    assert (box / "b.md").exists()
    assert inbox_mod.main(["--max-cost", "5", "--protect", "/old-fact.md"], paths=home) == 0
    (latest,) = [d for d in Dreams(home).list() if d["id"] != dream["id"]]
    assert latest["options"]["max_cost_usd"] == 5 and latest["options"]["protect"] == [
        "/old-fact.md"]
    assert not (box / "b.md").exists()


def test_store_rules_leave_fixed_files_alone(home, world):
    """The rules' cleanup cannot reach a fixed file (it is denied and written back), so the
    rules say so instead of contradicting the fixed-files note."""
    (home.home / "instructions").mkdir()
    (home.home / "instructions" / "general.md").write_text("NO-MONEY-VALUES")
    preload(home, "general:read_only:/money.md")
    f = home.home / "s.md"
    f.write_text("a session")
    sid = Sessions(home).import_source("text", [str(f)])["sessions"][0]
    runner = Runner()
    dreams = Dreams(home, runner=runner)
    d = dreams.create("general", [sid], options=DreamOptions(in_place=True))
    assert dreams.run(d["id"], progress=lambda m: None)["status"] == "completed"
    for system in runner.analyzer_systems() + runner.organizer_systems():
        assert "NO-MONEY-VALUES" in system
        assert "Files named as fixed are excluded" in system


# --- one store's error does not stop the others ---------------------------------------------

def test_cli_inbox_goes_on_after_an_unknown_inbox_folder(home, world, monkeypatch, capsys):
    _, _, box = world
    (home.home / "inbox" / "aaa-old").mkdir()
    note(box, "typo.md", "---\naction: remove\ntargets: [nope]\nreason: r\n---\n")
    monkeypatch.setattr(inbox_mod, "run_agent", Runner())
    base = ["--home", str(home.home), "inbox"]
    assert cli_main(base + ["plan"]) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["general"]["notes"][0]["status"] == "rejected"
    assert "aaa-old" in captured.err
    assert cli_main(base + ["run", "nosuch", "general"]) == 1
    assert "nosuch" in capsys.readouterr().err
    assert (box / "rejected" / "typo.md").exists()
