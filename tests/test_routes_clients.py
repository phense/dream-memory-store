"""Routes in mounts.json, hooks for Codex and Antigravity, and dms install --codex/--agy."""

import io
import json

import pytest

from dream_memory_store import cli, doctor
from dream_memory_store.install import install
from dream_memory_store.mount import Mount, commit, payload_cwd, session_start
from dream_memory_store.routes import parse, routes_path
from dream_memory_store.store import Stores

BASE = ["/opt/venv/bin/dms"]
ROUTES = {
    "default": ["general"],
    "routes": [
        {"project": "Claude/ops", "stores": ["ops:read_write:/_pinned.md", "general"]},
        {"project": "Claude/ops/web", "stores": ["web", "general"]},
    ],
}


@pytest.fixture
def stores(home):
    s = Stores(home)
    for name in ("general", "ops", "web"):
        s.create(name)
    routes_path(home.home).write_text(json.dumps(ROUTES))
    return s


def test_routes_pick_the_longest_whole_segment_match():
    routes = parse(ROUTES)
    assert routes.select("/home/u/Claude/ops") == ["ops:read_write:/_pinned.md", "general"]
    assert routes.select("/home/u/Claude/ops/src") == ["ops:read_write:/_pinned.md", "general"]
    assert routes.select("/home/u/Claude/ops/web/x") == ["web", "general"]
    assert routes.select("/home/u/Claude/ops-old") == ["general"]
    assert routes.select(None) == ["general"]
    assert parse({}).select("/x") == []


@pytest.mark.parametrize("data", [[], {"routes": [{"stores": ["a"]}]},
                                  {"default": "a"}, {"default": ["a"] * 9}])
def test_routes_reject_malformed_files(data):
    with pytest.raises(ValueError):
        parse(data)


def test_payload_cwd_for_each_client():
    assert payload_cwd({"cwd": "/a"}) == "/a"
    assert payload_cwd({"workspacePaths": ["", "/b"]}) == "/b"
    assert payload_cwd({}) is None


def test_session_start_output_per_client(stores):
    mounts = [Mount("general")]
    claude = json.loads(session_start(stores, mounts, "claude"))
    codex = json.loads(session_start(stores, mounts, "codex"))
    agy = json.loads(session_start(stores, mounts, "agy"))
    assert claude == codex
    note = claude["hookSpecificOutput"]["additionalContext"]
    assert "general" in note
    assert agy == {"injectSteps": [{"ephemeralMessage": note}]}
    assert session_start(stores, [], "agy") == "{}"


def test_commit_records_session_writes_for_agy(stores):
    stores.protect("ops", writable=True)
    (stores.mount(stores.get("ops")) / "note.md").write_text("hello\n")
    result = commit(stores, [Mount("ops", "read_write"), Mount("general")],
                    json.dumps({"conversationId": "c-1"}), "agy")
    assert result == "{}"
    log = stores.repo(stores.get("ops")).git("log", "-1", "--format=%B").stdout.decode()
    assert "agy session c-1" in log


def run_hook(monkeypatch, capsys, home, payload, *argv):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert cli.main(["--home", str(home.home), "hook", *argv]) == 0
    return capsys.readouterr()


def test_hook_session_start_routes_by_payload_cwd(stores, home, monkeypatch, capsys):
    res = run_hook(monkeypatch, capsys, home, {"workspacePaths": ["/h/Claude/ops/web"]},
                   "session-start", "--client", "agy")
    note = json.loads(res.out)["injectSteps"][0]["ephemeralMessage"]
    assert "- web:" in note and "- ops:" not in note
    res = run_hook(monkeypatch, capsys, home, {"cwd": "/h/Claude/ops"},
                   "session-start", "--client", "codex")
    note = json.loads(res.out)["hookSpecificOutput"]["additionalContext"]
    assert "- ops:" in note and "(read-write)" in note


def test_hook_errors_become_a_visible_line_not_a_failure(stores, home, monkeypatch, capsys):
    routes_path(home.home).write_text("{broken")
    res = run_hook(monkeypatch, capsys, home, {"cwd": "/x"}, "session-start", "--client", "codex")
    assert "Dream-Memory-Store" in json.loads(res.out)["hookSpecificOutput"]["additionalContext"]
    res = run_hook(monkeypatch, capsys, home, {"cwd": "/x"}, "commit", "--client", "codex")
    assert res.out.strip() == "{}"


def test_install_codex_routed_keeps_foreign_hooks(stores, home, tmp_path):
    hooks = tmp_path / "hooks.json"
    foreign = {"description": "x", "hooks": {"SessionStart": [
        {"matcher": "startup", "hooks": [{"type": "command", "command": "other start"}]}]}}
    hooks.write_text(json.dumps(foreign))
    specs = [Mount(*s.split(":")[:2]) if ":" in s else Mount(s)
             for s in parse(ROUTES).all_specs()]
    result = install(home, stores, specs, target="codex", settings=hooks, base=BASE,
                     routed=True)
    assert result["next"] and "permissions" not in result
    data = json.loads(hooks.read_text())
    assert data["description"] == "x"
    assert data["hooks"]["SessionStart"][1]["hooks"][0]["command"] == (
        "/opt/venv/bin/dms hook session-start --client codex")
    assert data["hooks"]["Stop"][0]["hooks"][0]["command"] == (
        "/opt/venv/bin/dms hook commit --client codex")
    assert any("general is writable" in w for w in result["warnings"])
    install(home, stores, [], target="codex", settings=hooks, uninstall=True)
    assert json.loads(hooks.read_text()) == foreign


def test_install_agy_writes_one_named_entry(stores, home, tmp_path):
    hooks = tmp_path / "hooks.json"
    hooks.write_text(json.dumps({"other": {"enabled": True}}))
    install(home, stores, [Mount("general")], target="agy", settings=hooks, base=BASE)
    data = json.loads(hooks.read_text())
    assert data["other"] == {"enabled": True}
    entry = data["dream-memory-store"]
    assert entry["enabled"] and "Stop" not in entry
    assert entry["SessionStart"][0]["command"] == (
        "/opt/venv/bin/dms hook session-start --client agy --store general:read_only")
    install(home, stores, [], target="agy", settings=hooks, uninstall=True)
    assert json.loads(hooks.read_text()) == {"other": {"enabled": True}}


def test_install_claude_routed_permissions_cover_all_routed_stores(stores, home, tmp_path):
    settings = tmp_path / "settings.json"
    specs = cli.parse_mounts(parse(ROUTES).all_specs())
    result = install(home, stores, specs, target="claude", settings=settings, base=BASE,
                     routed=True)
    root = home.memory_root.resolve().as_posix()
    assert result["hooks"]["SessionStart"] == "/opt/venv/bin/dms hook session-start --client claude"
    assert sorted(result["permissions"]["additionalDirectories"]) == [
        f"{root}/general", f"{root}/ops", f"{root}/web"]
    assert result["permissions"]["deny"] == [f"Edit(/{root}/general/**)", f"Edit(/{root}/web/**)"]


def test_cli_install_routes_and_routes_command(stores, home, tmp_path, capsys):
    hooks = tmp_path / "codex" / "hooks.json"
    assert cli.main(["--home", str(home.home), "install", "--codex", "--routes",
                     "--settings", str(hooks)]) == 0
    assert "hook session-start --client codex" in hooks.read_text()
    capsys.readouterr()
    assert cli.main(["--home", str(home.home), "routes", "--cwd", "/h/Claude/ops"]) == 0
    assert json.loads(capsys.readouterr().out)["stores"][0] == "ops:read_write:/_pinned.md"
    assert cli.main(["--home", str(home.home), "install", "--agy", "--routes",
                     "--store", "general"]) == 2


def test_doctor_checks_routes(stores, home):
    names = {c.name: c for c in doctor.check_routes(home, stores)}
    assert names["routes"].status == "ok"
    routes_path(home.home).write_text(json.dumps({"default": ["missing"]}))
    assert doctor.check_routes(home, stores)[0].status == "fail"


def test_nightly_state_name(stores, home, capsys, monkeypatch):
    from dream_memory_store.sessions import Sessions
    monkeypatch.setattr(Sessions, "import_source",
                        lambda self, source, **kw: {"counts": {}, "sessions": []})
    assert cli.main(["--home", str(home.home), "nightly", "--store", "general",
                     "--source", "agy", "--state", "general-agy"]) == 0
    assert (home.home / "nightly-general-agy.json").exists()
    assert not (home.home / "nightly-general.json").exists()
    assert cli.main(["--home", str(home.home), "nightly", "--store", "general",
                     "--state", "../x"]) == 2
