"""dms install --claude and dms doctor, against temporary settings files and homes."""

import json
from pathlib import Path

import pytest

from dream_memory_store import cli, doctor
from dream_memory_store.dream import Dreams
from dream_memory_store.install import dms_command, install_claude, is_own_command
from dream_memory_store.mount import Mount
from dream_memory_store.store import Stores

BASE = ["/opt/venv/bin/dms"]

FOREIGN = {
    "model": "opus",
    "hooks": {
        "SessionStart": [{"matcher": "startup",
                          "hooks": [{"type": "command", "command": "other-tool start"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}],
    },
    "permissions": {"allow": ["Bash(git status)"], "deny": ["Read(./.env)"]},
}


def setup(home, tmp_path, foreign=FOREIGN):
    stores = Stores(home)
    stores.create("team-wiki")
    stores.create("notes")
    settings = tmp_path / "claude" / "settings.json"
    if foreign is not None:
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps(foreign))
    return stores, settings


def mounts():
    return [Mount("team-wiki", "read_only", preload="/_pinned.md"),
            Mount("notes", "read_write")]


def test_install_adds_hooks_and_permissions_and_keeps_foreign_settings(home, tmp_path):
    stores, settings = setup(home, tmp_path)
    result = install_claude(home, stores, mounts(), settings=settings, base=BASE)
    assert result["changed"] and result["backup"]
    assert json.loads(Path(result["backup"]).read_text()) == FOREIGN
    data = json.loads(settings.read_text())
    assert data["model"] == "opus"
    start = data["hooks"]["SessionStart"]
    assert start[0] == FOREIGN["hooks"]["SessionStart"][0]
    assert start[1] == {"hooks": [{"type": "command", "command":
                        "/opt/venv/bin/dms hook claude-session-start --store"
                        " team-wiki:read_only:/_pinned.md --store notes:read_write"}]}
    stop = data["hooks"]["Stop"]
    assert stop[0] == FOREIGN["hooks"]["Stop"][0]
    assert stop[1]["hooks"][0]["command"] == ("/opt/venv/bin/dms hook claude-commit"
                                              " --store notes:read_write")
    root = home.memory_root.resolve().as_posix()
    perms = data["permissions"]
    assert perms["allow"] == ["Bash(git status)", f"Read(/{root}/team-wiki/**)",
                              f"Read(/{root}/notes/**)"]
    assert perms["deny"] == ["Read(./.env)", f"Edit(/{root}/team-wiki/**)"]
    assert perms["additionalDirectories"] == [f"{root}/team-wiki", f"{root}/notes"]


def test_install_is_idempotent_and_replaces_its_own_entries(home, tmp_path):
    stores, settings = setup(home, tmp_path)
    install_claude(home, stores, mounts(), settings=settings, base=BASE)
    first = settings.read_text()
    again = install_claude(home, stores, mounts(), settings=settings, base=BASE)
    assert not again["changed"] and again["backup"] is None
    assert settings.read_text() == first
    # a new run with fewer stores replaces, not adds
    install_claude(home, stores, [Mount("team-wiki")], settings=settings, base=BASE)
    data = json.loads(settings.read_text())
    assert len(data["hooks"]["SessionStart"]) == 2
    assert data["hooks"]["Stop"] == FOREIGN["hooks"]["Stop"]  # no read_write store left
    assert not any("notes" in d for d in data["permissions"]["additionalDirectories"])


def test_uninstall_restores_the_foreign_settings(home, tmp_path):
    stores, settings = setup(home, tmp_path)
    install_claude(home, stores, mounts(), settings=settings, base=BASE)
    result = install_claude(home, stores, [], settings=settings, uninstall=True)
    assert result["changed"]
    assert json.loads(settings.read_text()) == FOREIGN


def test_install_into_missing_file_and_uninstall_leaves_empty_object(home, tmp_path):
    stores, settings = setup(home, tmp_path, foreign=None)
    result = install_claude(home, stores, mounts(), settings=settings, base=BASE)
    assert result["backup"] is None and settings.exists()
    install_claude(home, stores, [], settings=settings, uninstall=True)
    assert json.loads(settings.read_text()) == {}
    install_claude(home, stores, [Mount("notes", "read_write")], settings=settings, base=BASE)
    assert "deny" not in json.loads(settings.read_text())["permissions"]
    install_claude(home, stores, [], settings=settings, uninstall=True)
    assert json.loads(settings.read_text()) == {}


def test_dry_run_writes_nothing(home, tmp_path):
    stores, settings = setup(home, tmp_path)
    result = install_claude(home, stores, mounts(), settings=settings, base=BASE, dry_run=True)
    assert result["changed"] and result["backup"] is None
    assert "hooks" in result["would_write"]
    assert json.loads(settings.read_text()) == FOREIGN
    assert list(settings.parent.iterdir()) == [settings]


def test_hook_commands_found_by_marker_also_with_python_module(home, tmp_path):
    assert is_own_command("/usr/bin/python3 -m dream_memory_store --home /x hook"
                          " claude-commit --store a:read_write")
    assert is_own_command("dms hook claude-session-start --store a")
    assert not is_own_command("other-tool hook claude-session-start")
    assert not is_own_command("dms store sync a")


def test_dms_command_uses_absolute_paths_and_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    script = tmp_path / "venv" / "bin" / "dms"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\n")
    default = tmp_path / "user" / ".local" / "share" / "dream-memory-store"
    assert dms_command(default, argv0=str(script)) == [str(script)]
    other = tmp_path / "data"
    assert dms_command(other, argv0="/somewhere/__main__.py", executable="/usr/bin/python3") \
        == ["/usr/bin/python3", "-m", "dream_memory_store", "--home", str(other.resolve())]


def test_install_warns_about_protected_read_write_store(home, tmp_path):
    stores, settings = setup(home, tmp_path)
    stores.protect("notes", writable=False)
    result = install_claude(home, stores, mounts(), settings=settings, base=BASE)
    assert any("dms store protect notes --writable" in w for w in result["warnings"])
    stores.protect("notes", writable=True)


def test_install_refuses_unknown_store_and_broken_settings(home, tmp_path):
    stores, settings = setup(home, tmp_path)
    with pytest.raises(Exception, match="not found"):
        install_claude(home, stores, [Mount("missing")], settings=settings, base=BASE)
    settings.write_text('{"hooks": []}')
    with pytest.raises(ValueError, match="hooks"):
        install_claude(home, stores, mounts(), settings=settings, base=BASE)


def test_cli_install_project_scope(home, tmp_path, capsys):
    Stores(home).create("team-wiki")
    project = tmp_path / "proj"
    project.mkdir()
    code = cli.main(["--home", str(home.home), "install", "--claude", "--scope", "project",
                     "--project-dir", str(project), "--store", "team-wiki"])
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["settings"] == str(project / ".claude" / "settings.json")
    command = json.loads((project / ".claude" / "settings.json").read_text())[
        "hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert "--home" in command and command.endswith("hook claude-session-start --store"
                                                     " team-wiki:read_only")
    assert "Stop" not in json.loads((project / ".claude" / "settings.json").read_text())["hooks"]


# --- doctor -------------------------------------------------------------------------------

def fake_claude(logged_in=True):
    def claude(args):
        if args == ["--version"]:
            return 0, "9.9.9 (Claude Code)\n"
        if args == ["auth", "status"]:
            return 0, json.dumps({"loggedIn": logged_in, "authMethod": "claude.ai"})
        raise AssertionError(args)
    return claude


def by_name(checks):
    return {c.name: c for c in checks}


def run(home, **kw):
    kw.setdefault("claude", fake_claude())
    kw.setdefault("find_claude", lambda: "/usr/bin/claude")
    kw.setdefault("env", {})
    kw.setdefault("codex_hooks", Path("/nonexistent/codex/hooks.json"))
    return by_name(doctor.run_checks(home, Stores(home), **kw))


def test_doctor_all_ok(home):
    stores = Stores(home)
    wiki = stores.create("team-wiki")["id"]
    stores.create_memory(wiki, "/_index.md", "[[a]] - a\n")
    stores.create_memory(wiki, "/a.md", "a fact")
    checks = run(home)
    assert {c.status for c in checks.values()} == {"ok"}
    assert checks["claude"].detail == "/usr/bin/claude (9.9.9 (Claude Code))"
    assert checks["store team-wiki: memories"].detail == "2 of 10,000"


def test_doctor_fails_without_cli_or_login(home, tmp_path):
    def missing():
        raise RuntimeError("claude CLI not found")
    assert run(home, find_claude=missing)["claude"].status == "fail"
    checks = run(home, claude=fake_claude(logged_in=False),
                 env={"DMS_CLAUDE_TOKEN_FILE": str(tmp_path / "none")})
    assert checks["login"].status == "fail"
    token = tmp_path / "token"
    token.write_text("x")
    token.chmod(0o644)
    checks = run(home, claude=fake_claude(logged_in=False),
                 env={"DMS_CLAUDE_TOKEN_FILE": str(token)})
    assert checks["login"].status == "ok"
    assert checks["token file"].status == "warn" and "chmod 600" in checks["token file"].fix
    token.chmod(0o600)
    checks = run(home, claude=fake_claude(logged_in=False),
                 env={"DMS_CLAUDE_TOKEN_FILE": str(token)})
    assert checks["token file"].status == "ok"


def test_doctor_api_key_rule(home):
    assert run(home, env={"ANTHROPIC_API_KEY": "k"})["api key"].status == "warn"
    used = run(home, env={"ANTHROPIC_API_KEY": "k", "DMS_USE_API_KEY": "1"})["api key"]
    assert used.status == "ok" and "billed" in used.detail


def test_doctor_store_warnings(home, monkeypatch):
    stores = Stores(home)
    s = stores.create("big")
    mount = Path(s["mount_path"])
    (mount / "_index.md").write_text("[[x]] - " + "y" * 25_000)
    stores.sync(s["id"], actor="t")
    (mount / "loose.md").write_text("not synced")
    monkeypatch.setattr(doctor, "WARN_MEMORIES", 0)
    checks = run(home)
    assert checks["store big: git"].status == "warn"
    assert "dms store sync big" in checks["store big: git"].fix
    assert checks["store big: index"].status == "warn"
    assert checks["store big: memories"].status == "warn"
    monkeypatch.setattr(doctor, "MAX_MEMORIES", 1)
    assert run(home)["store big: memories"].status == "fail"


def test_doctor_stale_running_dream(home):
    stores = Stores(home)
    s = stores.create("w")
    dreams = Dreams(home)
    dreams.db.execute(
        "insert into dreams(id,status,inputs,model,created_at,pid) values(?,?,?,?,?,?)",
        ("drm_stale", "running", json.dumps([{"type": "memory_store",
                                               "memory_store_id": s["id"]}]),
         "sonnet", "2026-01-01T00:00:00Z", 999_999_999))
    checks = run(home, alive=lambda pid: False)
    assert checks["dream drm_stale"].status == "fail"
    assert "dms dream cancel drm_stale" in checks["dream drm_stale"].fix
    assert run(home, alive=lambda pid: True)["dream drm_stale"].status == "ok"


def test_doctor_report_and_exit_code(home, capsys, monkeypatch):
    monkeypatch.setattr(doctor, "run_claude", fake_claude(logged_in=False))
    monkeypatch.setattr(doctor, "claude_binary", lambda: "/usr/bin/claude")
    monkeypatch.setenv("DMS_CLAUDE_TOKEN_FILE", str(home.home / "no-token"))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    assert cli.main(["--home", str(home.home), "doctor", "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False
    assert any(c["name"] == "login" and c["status"] == "fail" for c in result["checks"])
    text = doctor.report(doctor.run_checks(home, Stores(home), claude=fake_claude(),
                                           find_claude=lambda: "/c", env={}))
    assert text.splitlines()[0].startswith("ok    claude: /c")
