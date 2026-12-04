"""dms conflicts, the honest organize help, and Codex hook trust."""

import json
from pathlib import Path

import pytest

import dream_memory_store.cli as cli
from dream_memory_store import codex_trust, doctor
from dream_memory_store.audit import audit_store, conflicts
from dream_memory_store.cli import build_parser, main
from dream_memory_store.store import Stores

OWN = "/opt/venv/bin/dms hook session-start --client codex"


def test_conflicts_lists_lines_outside_code(tmp_path):
    (tmp_path / "a.md").write_text("fact\n- CONFLICT: A says 1; B says 2\n```\nCONFLICT in code\n```\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.md").write_text("CONFLICTS are not counted; see CONFLICT: x vs y\n")
    found = conflicts(tmp_path)
    assert [(c["path"], c["line"]) for c in found] == [("/a.md", 2), ("/sub/b.md", 1)]
    assert found[0]["text"] == "- CONFLICT: A says 1; B says 2"
    assert audit_store(tmp_path)["conflicts_count"] == 2


def test_conflicts_cli(home, capsys):
    stores = Stores(home)
    store = stores.create("ops")
    stores.create_memory(store["id"], "/x.md", "CONFLICT: old vs new\n")
    assert main(["--home", str(home.home), "conflicts", "ops"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["count"] == 1 and result["conflicts"][0]["path"] == "/x.md"
    assert main(["--home", str(home.home), "conflicts", "ops", "--count"]) == 0
    assert capsys.readouterr().out.strip() == "1"


def test_organize_help_says_what_it_does_not_do():
    sub = next(a for a in build_parser()._actions if a.dest == "cmd")
    dream = next(a for a in sub.choices["dream"]._actions if a.dest == "action")
    text = " ".join(a.help or "" for a in dream._choices_actions if a.dest == "organize")
    assert "no thorough de-duplication" in text


class FakeServer:
    def __init__(self, hooks):
        self.hooks, self.calls = hooks, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def request(self, method, params):
        self.calls.append((method, params))
        if method == "hooks/list":
            return {"data": [{"cwd": params["cwds"][0], "hooks": self.hooks}]}
        if method == "config/batchWrite":
            for edit in params["edits"]:
                for h in self.hooks:
                    if edit["keyPath"] == f"hooks.state.{json.dumps(h['key'])}.trusted_hash":
                        h["trustStatus"] = "trusted"
            return {}
        raise AssertionError(method)


def hook(key, command, status, event="sessionStart"):
    return {"key": key, "eventName": event, "command": command, "trustStatus": status,
            "currentHash": "sha256:" + key[-1] * 8}


def test_trust_only_untrusted_dms_hooks():
    server = FakeServer([
        hook("/h/hooks.json:session_start:0:0", OWN, "untrusted"),
        hook("/h/hooks.json:stop:0:0", "dms hook commit --client codex", "modified", "stop"),
        hook("/h/hooks.json:session_start:1:0", "bash other.sh", "untrusted"),
        hook("/h/hooks.json:session_start:2:0", OWN + " --store x", "trusted"),
    ])
    result = codex_trust.trust_dms_hooks(Path("/h"), server_factory=lambda cwd: server)
    assert result["trusted"] == ["/h/hooks.json:session_start:0:0", "/h/hooks.json:stop:0:0"]
    edits = next(p for m, p in server.calls if m == "config/batchWrite")["edits"]
    assert edits[0] == {"keyPath": 'hooks.state."/h/hooks.json:session_start:0:0".trusted_hash',
                        "mergeStrategy": "replace", "value": "sha256:00000000"}
    assert {h["trustStatus"] for h in result["hooks"]} == {"trusted"}
    assert len(result["hooks"]) == 3  # the foreign hook is not listed
    assert server.hooks[2]["trustStatus"] == "untrusted"


def test_doctor_codex_check(tmp_path):
    hooks_file = tmp_path / "hooks.json"
    assert doctor.check_codex(hooks_file, status=lambda: []) == []  # no file
    hooks_file.write_text(json.dumps({"hooks": {"SessionStart": [
        {"hooks": [{"type": "command", "command": "bash other.sh"}]}]}}))
    assert doctor.check_codex(hooks_file, status=lambda: []) == []  # no dms hook
    hooks_file.write_text(json.dumps({"hooks": {"SessionStart": [
        {"hooks": [{"type": "command", "command": OWN}]}]}}))
    [check] = doctor.check_codex(hooks_file, status=lambda: [hook("k:0", OWN, "untrusted")])
    assert check.status == "warn" and "--trust" in check.fix
    [check] = doctor.check_codex(hooks_file, status=lambda: [hook("k:0", OWN, "trusted")])
    assert check.status == "ok"

    def broken():
        raise codex_trust.CodexError("codex CLI not found")
    [check] = doctor.check_codex(hooks_file, status=broken)
    assert check.status == "warn" and "codex CLI not found" in check.detail


def test_install_codex_trust(home, tmp_path, capsys, monkeypatch):
    Stores(home).create("ops")
    hooks_file = tmp_path / "hooks.json"
    calls = []

    def fake_trust(project_dir):
        calls.append(project_dir)
        return {"trusted": ["k"], "hooks": [hook("k:0", OWN, "trusted")]}

    monkeypatch.setattr(cli, "trust_codex", fake_trust)
    base = ["--home", str(home.home), "install", "--codex", "--store", "ops",
            "--settings", str(hooks_file)]
    assert main(base) == 0
    assert "--trust" in json.loads(capsys.readouterr().out)["next"]
    hooks_file.unlink()
    assert main(base + ["--trust"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["trust"]["trusted"] == ["k"] and "next" not in result and calls == [None]
    assert main(["--home", str(home.home), "install", "--claude", "--store", "ops",
                 "--settings", str(tmp_path / "s.json"), "--trust"]) == 2
