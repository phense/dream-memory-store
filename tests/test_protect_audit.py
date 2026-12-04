"""Fixed files in dreams, and the store audit (secrets, dead links, contacts)."""

import json
from pathlib import Path

from dream_memory_store import doctor
from dream_memory_store.audit import audit_store, diff, secret_kinds
from dream_memory_store.cli import main
from dream_memory_store.dream import DreamOptions, Dreams, preloaded_paths
from dream_memory_store.runner import AgentResult
from dream_memory_store.sessions import Sessions
from dream_memory_store.store import Stores

PINNED = "# Fixed rules\n- never do X\n"


class VandalRunner:
    """Analyzers rewrite the pinned file and delete the other fixed one; the organizer turns
    the pinned file into a stub and writes a dead link and a credential."""

    def __init__(self):
        self.calls = []

    def __call__(self, *, message, write_dirs, deny_paths=(), **kw):
        self.calls.append({"message": message, "deny": [Path(p) for p in deny_paths]})
        mem = Path(write_dirs[0])
        if "Your assigned transcript file" in message:
            (mem / "_pinned.md").write_text("rewritten by an analyzer")
            (mem / "rules" / "fixed.md").unlink(missing_ok=True)
            (mem / "note.md").write_text("---\nname: note\n---\nsee [[nowhere]] and [[existing]]\n")
            return AgentResult(True, '{"summary": "ok"}', cost_usd=0.01)
        (mem / "_pinned.md").write_text("MOVED TO [[note]]")
        with open(mem / "note.md", "a") as f:
            f.write("password: Hunter2Hunter2!\n")
        return AgentResult(True, '{"index_entries": 1, "changes": []}')


def make(home, tmp_path, n=2):
    stores, sessions = Stores(home), Sessions(home)
    store = stores.create("Ops", "ops memory")
    stores.create_memory(store["id"], "/_pinned.md", PINNED)
    stores.create_memory(store["id"], "/rules/fixed.md", "fixed text")
    stores.create_memory(store["id"], "/existing.md", "kept")
    ids = []
    for i in range(n):
        f = tmp_path / f"s{i}.md"
        f.write_text(f"session {i}")
        ids += sessions.import_source("text", [str(f)])["sessions"]
    return stores, store, ids


def test_fixed_files_are_denied_and_restored(home, tmp_path):
    stores, store, ids = make(home, tmp_path)
    (home.home / "mounts.json").write_text(json.dumps(
        {"routes": [{"project": "x", "stores": ["ops:read_write:/_pinned.md"]}]}))
    runner = VandalRunner()
    dreams = Dreams(home, runner=runner)
    dream = dreams.create(store["id"], ids, options=DreamOptions(
        in_place=True, protect=["rules/fixed.md"]))
    done = dreams.run(dream["id"], progress=lambda m: None)
    assert done["status"] == "completed", done["error"]
    mount = Path(store["mount_path"])
    assert (mount / "_pinned.md").read_text() == PINNED
    assert (mount / "rules" / "fixed.md").read_text() == "fixed text"
    protected = done["report"]["protected"]
    assert protected["paths"] == ["/_pinned.md", "/rules/fixed.md"]
    stages = {(r["path"], r["was"]) for r in protected["restored"]}
    assert ("/_pinned.md", "changed") in stages and ("/rules/fixed.md", "deleted") in stages
    assert any(r["stage"] == "organizer:final" for r in protected["restored"])
    assert "/_pinned.md" not in done["report"]["stubs_removed"]
    # every agent got the deny rules and was told which files are fixed
    for call in runner.calls:
        assert {p.name for p in call["deny"]} == {"_pinned.md", "fixed.md"}
        assert "These files are fixed" in call["message"] and "/_pinned.md" in call["message"]
    # the restored content never became a version
    versions = stores.list_versions(store["id"], limit=200)
    pinned_texts = {stores.retrieve_version(store["id"], v["id"]).get("content")
                    for v in versions if v["path"] == "/_pinned.md"}
    assert "rewritten by an analyzer" not in pinned_texts


def test_dream_report_carries_the_audit(home, tmp_path):
    stores, store, ids = make(home, tmp_path)
    dreams = Dreams(home, runner=VandalRunner())
    dream = dreams.create(store["id"], ids, options=DreamOptions(in_place=True,
                                                                 protect=["/_pinned.md"]))
    done = dreams.run(dream["id"], progress=lambda m: None)
    audit = done["report"]["audit"]
    assert audit["dead_links_count"] == 1 and audit["dead_links"][0]["target"] == "nowhere"
    assert audit["new_dead_links"] == 1 and audit["dead_links"][0]["new"]
    assert audit["secrets_count"] == 1 and audit["new_secrets"] == 1
    assert audit["secrets"][0] == {"path": "/note.md", "line": 5,
                                   "kind": "credential assignment", "new": True}
    assert "Hunter2" not in json.dumps(done)  # the value is never reported


def test_preloaded_paths_come_from_the_routes(home, tmp_path):
    stores, store, _ = make(home, tmp_path, n=0)
    stores.create("Other", "")
    (home.home / "mounts.json").write_text(json.dumps({
        "default": ["other:read_only:/x.md"],
        "routes": [{"project": "a", "stores": ["ops:read_write:/_pinned.md", "ops"]},
                   {"project": "b", "stores": ["Ops:read_only:_pinned.md", "missing:read_only:/y"]}]}))
    assert preloaded_paths(home, stores, store["id"]) == ["/_pinned.md"]
    (home.home / "mounts.json").write_text("{broken")
    assert preloaded_paths(home, stores, store["id"]) == []


def test_secret_kinds():
    assert secret_kinds("password: Neufeld2026!x") == ["credential assignment"]
    assert secret_kinds("-----BEGIN OPENSSH PRIVATE KEY-----") == ["private key"]
    assert secret_kinds("key AKIAABCDEFGHIJKLMNOP") == ["AWS access key"]
    assert "GitHub token" in secret_kinds("ghp_" + "a" * 36)
    for clean in ("Kennwort = $NWB_ADMIN_PW", "token: <your-token>", "pwd: in env/kerberos.env",
                  "Admin-Token: Argon2id-Hash (m=1)", "Token: [[deploy-token]]",
                  "password: gespeichert", "the token is short"):
        assert secret_kinds(clean) == [], clean


def test_audit_links_code_and_contacts(tmp_path):
    (tmp_path / "group").mkdir()
    (tmp_path / "group" / "_index.md").write_text("- [[a]]\n")
    (tmp_path / "a.md").write_text(
        "[[group/_index]] [[A|alias]] [[a#part]] [[b]] `[[in-code]]`\n"
        "```\n[[fenced]]\n```\n"
        "mail x@example.com, X@Example.com, phone +49 7131 123456, 07131 123456\n")
    result = audit_store(tmp_path, ["/a.md", "/_pinned.md"])
    assert [d["target"] for d in result["dead_links"]] == ["b"]
    assert result["contacts"] == {"emails": 1, "phones": 2}
    assert result["protected_missing"] == ["/_pinned.md"]
    later = audit_store(tmp_path)
    assert diff(result, later)["new_dead_links"] == 0


def test_doctor_and_cli_report_the_audit(home, tmp_path, capsys):
    stores, store, _ = make(home, tmp_path, n=0)
    stores.create_memory(store["id"], "/bad.md", "see [[gone]]\napi_key = AbC123dEf456GhI789\n")
    check = doctor.check_audit(stores, stores.get(store["id"]))
    assert check.status == "warn" and "1 possible secret" in check.detail
    assert "1 dead [[link(s)]]" in check.detail and check.fix.startswith("dms store audit")
    assert main(["--home", str(home.home), "store", "audit", "ops"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["slug"] == "ops" and printed["secrets_count"] == 1
    assert "AbC123" not in json.dumps(printed)


def test_cli_passes_protect(home, tmp_path):
    stores, store, ids = make(home, tmp_path)
    assert main(["--home", str(home.home), "dream", "create", "--store", "ops", "--sessions",
                 ids[0], "--protect", "rules/fixed.md", "--protect", "/_pinned.md"]) == 0
    dream = Dreams(home).list()[0]
    assert dream["options"]["protect"] == ["/rules/fixed.md", "/_pinned.md"]
