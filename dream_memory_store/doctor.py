"""``dms doctor``: check that this machine can run dreams and serve its stores.

Each check ends ``ok``, ``warn`` or ``fail``; any ``fail`` makes ``dms doctor`` exit with 1.
The checks cover the Claude Code CLI and its login, the API-key rule of the agent runner,
git, free space for ``DMS_HOME`` and the temporary directory, the state of every store
(git repository, uncommitted files, memory count, size of ``_index.md``, the audit of
``audit.py``: possible secrets, dead links, missing fixed files) and dreams that are
recorded as ``running`` although their process is gone.

The calls to ``claude`` go through one injectable function, so tests run without the CLI.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .audit import audit_store, summary
from .config import Paths
from .dream import pid_alive
from .mount import LARGE_INDEX_BYTES
from .runner import TOKEN_FILE, child_env, claude_binary
from .store import MAX_MEMORIES, Stores

MIN_FREE_BYTES = 1 << 30  # 1 GB
TOKEN_WARN_DAYS = 335  # a token from `claude setup-token` lasts one year
TOKEN_FAIL_DAYS = 365
WARN_MEMORIES = 9_000


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""


def run_claude(args: list[str], timeout: int = 30) -> tuple[int, str]:
    """``claude <args>`` with the agents' environment; (exit code, standard output)."""
    proc = subprocess.run([claude_binary(), *args], capture_output=True, text=True,
                          timeout=timeout, env=child_env(), stdin=subprocess.DEVNULL)
    return proc.returncode, proc.stdout


def _gb(n: int) -> str:
    return f"{n / (1 << 30):.1f} GB"


def _space(name: str, directory: Path, fix: str) -> Check:
    try:
        free = shutil.disk_usage(directory).free
    except OSError as exc:
        return Check(name, "fail", f"{directory}: {exc}")
    if free < MIN_FREE_BYTES:
        return Check(name, "warn", f"{directory}: only {_gb(free)} free", fix)
    return Check(name, "ok", f"{directory}: {_gb(free)} free")


def check_claude(claude, env, find=claude_binary, now: float | None = None) -> list[Check]:
    checks: list[Check] = []
    try:
        binary = find()
    except RuntimeError:
        return [Check("claude", "fail", "claude CLI not found",
                      "install Claude Code, or set DMS_CLAUDE_BIN to its path")]
    try:
        code, out = claude(["--version"])
        version = out.strip().splitlines()[0] if code == 0 and out.strip() else f"exit {code}"
    except (OSError, subprocess.SubprocessError) as exc:
        return [Check("claude", "fail", f"{binary}: {exc}")]
    checks.append(Check("claude", "ok" if code == 0 else "fail", f"{binary} ({version})"))

    logged_in, method = False, ""
    try:
        code, out = claude(["auth", "status"])
        status = json.loads(out) if out.strip() else {}
        logged_in = bool(status.get("loggedIn"))
        method = str(status.get("authMethod") or "")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, AttributeError):
        pass
    token_file = Path(env.get("DMS_CLAUDE_TOKEN_FILE") or TOKEN_FILE).expanduser()
    if logged_in:
        checks.append(Check("login", "ok", f"logged in ({method or 'unknown method'})"))
    elif env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        checks.append(Check("login", "ok", "CLAUDE_CODE_OAUTH_TOKEN is set"))
    elif token_file.is_file():
        checks.append(Check("login", "ok", f"token file {token_file}"))
    else:
        checks.append(Check("login", "fail", "no Claude login and no token file",
                            "run `claude` and log in, or save a token from `claude setup-token`"
                            f" in {token_file}"))
    if token_file.is_file():
        mode = token_file.stat().st_mode & 0o777
        if mode & 0o077:
            checks.append(Check("token file", "warn", f"{token_file} has mode {mode:o}",
                                f"chmod 600 {token_file}"))
        else:
            checks.append(Check("token file", "ok", f"{token_file} (mode {mode:o})"))
        checks.append(check_token_age(token_file, now))
    return checks


def check_token_age(token_file: Path, now: float | None = None) -> Check:
    """Age of the token file by its modification time: a token from `claude setup-token`
    lasts one year, so warn from about 11 months on and fail after a year."""
    days = int(((now or time.time()) - token_file.stat().st_mtime) // 86400)
    fix = (f"run `claude setup-token` and save the new token in {token_file}"
           " (the file's date is the token's age)")
    if days >= TOKEN_FAIL_DAYS:
        return Check("token age", "fail", f"{token_file} is {days} days old: the token has"
                                         " probably expired", fix)
    if days >= TOKEN_WARN_DAYS:
        return Check("token age", "warn", f"{token_file} is {days} days old; tokens last"
                                         f" {TOKEN_FAIL_DAYS} days", fix)
    return Check("token age", "ok", f"{days} days old (renew after {TOKEN_WARN_DAYS})")


def check_api_key(env) -> Check:
    if not env.get("ANTHROPIC_API_KEY"):
        return Check("api key", "ok", "ANTHROPIC_API_KEY not set; dreams use the Claude login")
    if env.get("DMS_USE_API_KEY") == "1":
        return Check("api key", "ok", "ANTHROPIC_API_KEY set and used (DMS_USE_API_KEY=1):"
                                      " dreams are billed to the API key")
    return Check("api key", "warn", "ANTHROPIC_API_KEY is set but ignored by dreams",
                 "nothing to do if the Claude login should pay; set DMS_USE_API_KEY=1 to"
                 " bill the API key instead")


def check_git() -> Check:
    git = shutil.which("git")
    if not git:
        return Check("git", "warn", "git not found: stores work, but keep no git history",
                     "install git")
    proc = subprocess.run(["git", "--version"], capture_output=True, text=True)
    return Check("git", "ok", proc.stdout.strip() or git)


def check_home(paths: Paths) -> list[Check]:
    home = paths.home
    try:
        with tempfile.NamedTemporaryFile(dir=home, prefix=".doctor-"):
            pass
        checks = [Check("home", "ok", f"{home} is writable")]
    except OSError as exc:
        checks = [Check("home", "fail", f"{home} is not writable: {exc}",
                        "fix the permissions, or point DMS_HOME / --home elsewhere")]
    checks.append(_space("home space", home, "free space, `dms dream prune-records`, or move"
                                              " DMS_HOME to a larger disk"))
    return checks


def check_store(stores: Stores, store: dict) -> list[Check]:
    slug = store["slug"]
    checks: list[Check] = []
    repo = stores.repo(store)
    if not shutil.which("git"):
        pass  # reported once by check_git
    elif not repo.exists():
        checks.append(Check(f"store {slug}: git", "warn", "no git repository",
                            f"dms store git-rebuild {slug}"))
    else:
        proc = repo.git("status", "--porcelain", check=False)
        dirty = [line for line in proc.stdout.decode("utf-8", "replace").splitlines() if line]
        if proc.returncode != 0:
            checks.append(Check(f"store {slug}: git", "warn",
                                proc.stderr.decode("utf-8", "replace").strip()[-200:],
                                f"dms store git-rebuild {slug}"))
        elif dirty:
            checks.append(Check(f"store {slug}: git", "warn",
                                f"{len(dirty)} uncommitted path(s) in the mount",
                                f"dms store sync {slug} --actor manual"))
        else:
            head = (repo.head() or "none")[:12]
            checks.append(Check(f"store {slug}: git", "ok", f"clean, HEAD {head}"))
    count = store["memory_count"]
    if count >= MAX_MEMORIES:
        checks.append(Check(f"store {slug}: memories", "fail",
                            f"{count:,} of {MAX_MEMORIES:,}: new files are refused",
                            "delete or split memories (see troubleshooting T-06)"))
    elif count > WARN_MEMORIES:
        checks.append(Check(f"store {slug}: memories", "warn",
                            f"{count:,} of {MAX_MEMORIES:,}",
                            "delete or split memories before the limit (see T-06)"))
    else:
        checks.append(Check(f"store {slug}: memories", "ok", f"{count:,} of {MAX_MEMORIES:,}"))
    index = Path(store["mount_path"]) / "_index.md"
    if index.exists():
        size = index.stat().st_size
        if size > LARGE_INDEX_BYTES:
            checks.append(Check(f"store {slug}: index", "warn",
                                f"_index.md is {round(size / 1000)} KB",
                                f"dms dream organize --store {slug} (gives the index levels)"))
        else:
            checks.append(Check(f"store {slug}: index", "ok",
                                f"_index.md is {max(1, round(size / 1000))} KB"))
    else:
        checks.append(Check(f"store {slug}: index", "ok", "no _index.md yet"))
    checks.append(check_audit(stores, store))
    return checks


def check_audit(stores: Stores, store: dict) -> Check:
    """Possible secrets, dead links and missing fixed files; contact counts as detail."""
    from .dream import preloaded_paths
    slug = store["slug"]
    result = audit_store(store["mount_path"], preloaded_paths(stores.paths, stores,
                                                             store["id"]))
    bad = result["secrets_count"] or result["dead_links_count"] or result["protected_missing"]
    return Check(f"store {slug}: audit", "warn" if bad else "ok", summary(result, slug),
                 f"dms store audit {slug} (lists every finding)" if bad else "")


def check_dreams(stores: Stores, alive=pid_alive) -> list[Check]:
    checks = []
    for r in stores.db.execute("select id, pid from dreams where status='running'"
                               " order by created_at"):
        if alive(r["pid"]):
            checks.append(Check(f"dream {r['id']}", "ok", f"running (pid {r['pid']})"))
        else:
            checks.append(Check(f"dream {r['id']}", "fail",
                                f"recorded as running, but process {r['pid']} is gone",
                                f"dms dream cancel {r['id']} && dms dream resume {r['id']}"
                                " --wait (dms nightly does this itself for its store)"))
    if not checks:
        checks.append(Check("dreams", "ok", "no dream recorded as running"))
    return checks


def check_routes(paths: Paths, stores: Stores) -> list[Check]:
    """``mounts.json``, if present: it parses, and every store it names exists."""
    from . import routes as routing
    from .cli import parse_mounts
    from .store import StoreError

    file = routing.routes_path(paths.home)
    if not file.exists():
        return []
    try:
        routes = routing.load(paths.home)
        for spec in parse_mounts(routes.all_specs()):
            stores.get(spec.store)
    except (ValueError, KeyError, OSError, StoreError) as exc:
        return [Check("routes", "fail", f"{file}: {exc}",
                      "fix mounts.json; until then hooks mount nothing and say why")]
    return [Check("routes", "ok", f"{len(routes.routes)} routes,"
                                  f" default {len(routes.default)} stores")]


def check_codex(hooks_file: Path | None = None, status=None) -> list[Check]:
    """Only when Codex's ``hooks.json`` holds dms hooks: are they trusted? Codex skips
    untrusted hooks without a word, so a session would start without its stores."""
    from . import codex_trust
    hooks_file = hooks_file or codex_trust.codex_hooks_file()
    if not codex_trust.has_dms_hooks(hooks_file):
        return []
    try:
        hooks = (status or codex_trust.status)()
    except (codex_trust.CodexError, OSError) as exc:
        return [Check("codex hooks", "warn", f"could not ask codex app-server: {exc}",
                      "check `codex --version`, or set DMS_CODEX_BIN")]
    open_ = [h for h in hooks if h.get("trustStatus") in codex_trust.UNTRUSTED]
    if open_:
        names = ", ".join(f"{h['eventName']} ({h['trustStatus']})" for h in open_)
        return [Check("codex hooks", "warn", f"{len(open_)} dms hook(s) not trusted, Codex"
                                             f" skips them: {names}",
                      "dms install --codex --trust (with the --store or --routes you"
                      " installed with)")]
    return [Check("codex hooks", "ok", f"{len(hooks)} dms hook(s) trusted")]


def run_checks(paths: Paths, stores: Stores, *, claude=None, find_claude=None,
               env=None, alive=pid_alive, now: float | None = None,
               codex_hooks: Path | None = None, codex_status=None) -> list[Check]:
    """All checks in order. ``claude(args) -> (exit code, stdout)`` and ``find_claude``
    replace the CLI in tests; ``alive(pid)`` replaces the process check."""
    env = os.environ if env is None else env
    checks = check_claude(claude or run_claude, env, find_claude or claude_binary, now)
    checks.append(check_api_key(env))
    checks.append(check_git())
    checks += check_home(paths)
    checks.append(_space("temp space", Path(tempfile.gettempdir()),
                         "free space, or point TMPDIR at a larger disk"))
    for store in stores.list(include_archived=True):
        checks += check_store(stores, store)
    checks += check_routes(paths, stores)
    checks += check_codex(codex_hooks, codex_status)
    checks += check_dreams(stores, alive)
    return checks


def report(checks: list[Check], as_json: bool = False) -> str:
    if as_json:
        return json.dumps({"ok": not any(c.status == "fail" for c in checks),
                           "checks": [asdict(c) for c in checks]}, indent=1, ensure_ascii=False)
    lines = []
    for c in checks:
        lines.append(f"{c.status:<4}  {c.name}: {c.detail}")
        if c.fix and c.status != "ok":
            lines.append(f"      fix: {c.fix}")
    return "\n".join(lines)
