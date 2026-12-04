"""Run one dreaming agent as an isolated, headless Claude Code process.

Each agent is ``claude -p`` with:

- ``--model <alias>``: ``sonnet`` resolves to the newest Sonnet at run time, so a new
  release is picked up without a code change; the id actually used is recorded.
- the local Claude account (OAuth login or ``CLAUDE_CODE_OAUTH_TOKEN`` from
  ``claude setup-token``); ``ANTHROPIC_API_KEY`` is removed from the child environment so
  the subscription is used, unless ``DMS_USE_API_KEY=1``.
- isolation: no user/project settings, hooks, plugins, MCP servers, skills or session
  persistence, so a dream neither loads this machine's instructions nor records itself as a
  new session to be dreamed over later.
- file tools only (Read, Write, Edit, Glob, Grep): no shell, no web. Writes outside the
  memory directory are denied by permission rules and, for inputs, by file modes; fixed
  files inside it (``deny_paths``) by deny rules.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

FILE_TOOLS = ("Read", "Write", "Edit", "Glob", "Grep")
READ_TOOLS = ("Read", "Glob", "Grep")


@dataclass
class AgentResult:
    ok: bool
    text: str
    usage: dict = field(default_factory=dict)
    cost_usd: float = 0.0
    models: list[str] = field(default_factory=list)
    turns: int = 0
    seconds: float = 0.0
    error: str | None = None
    denials: list = field(default_factory=list)


def claude_binary() -> str:
    found = os.environ.get("DMS_CLAUDE_BIN") or shutil.which("claude")
    if not found:
        raise RuntimeError("claude CLI not found; install Claude Code or set DMS_CLAUDE_BIN")
    return found


TOKEN_FILE = Path.home() / ".config" / "dream-memory-store" / "claude-oauth-token"


def child_env() -> dict:
    """The agent's environment: the local Claude account, never an API key by accident.

    On a machine without an interactive login, a long-lived token from ``claude setup-token``
    in ``~/.config/dream-memory-store/claude-oauth-token`` (or ``DMS_CLAUDE_TOKEN_FILE``) is
    passed as ``CLAUDE_CODE_OAUTH_TOKEN``.
    """
    env = dict(os.environ)
    if env.get("DMS_USE_API_KEY") != "1":
        env.pop("ANTHROPIC_API_KEY", None)
    token_file = Path(env.get("DMS_CLAUDE_TOKEN_FILE") or TOKEN_FILE)
    if "CLAUDE_CODE_OAUTH_TOKEN" not in env and token_file.is_file():
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token_file.read_text(encoding="utf-8").strip()
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


def _abs_rule(tool: str, directory: Path) -> str:
    # Claude Code permission rules take absolute paths with a leading '//'.
    return f"{tool}(/{directory.resolve().as_posix()}/**)"


def run_agent(*, system_prompt: str, message: str, cwd: Path, model: str,
              write_dirs: list[Path], read_dirs: list[Path], tools=FILE_TOOLS,
              timeout_s: int = 1800, log_path: Path | None = None,
              register_pid=None, deny_paths: list[Path] = ()) -> AgentResult:
    # Every tool use must match a path-scoped allow rule; anything else is refused without a
    # prompt (dontAsk). A bare "Write" allow rule would permit writes anywhere.
    allow = []
    for directory in write_dirs:
        allow += [_abs_rule(t, directory) for t in tools]
    for directory in read_dirs:
        allow += [_abs_rule(t, directory) for t in tools if t in READ_TOOLS]
    settings = {"disableAllHooks": True}
    cmd = [
        claude_binary(), "-p",
        "--model", model,
        "--output-format", "json",
        "--setting-sources", "",
        "--settings", json.dumps(settings),
        "--no-session-persistence",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--tools", ",".join(tools),
        "--allowedTools", *allow,
        "--permission-mode", "dontAsk",
        "--system-prompt", system_prompt,
    ]
    if deny_paths:  # deny rules win over the allow rules; Edit covers Write and Edit
        cmd += ["--disallowedTools",
                *[f"Edit(/{Path(p).resolve().as_posix()})" for p in deny_paths]]
    for directory in [*write_dirs, *read_dirs]:
        cmd += ["--add-dir", str(directory)]
    cmd += ["--", message]
    started = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=cwd, env=child_env(), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    if register_pid:
        register_pid(proc.pid, True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)
        stdout, stderr = proc.communicate()
        return AgentResult(False, stdout or "", seconds=time.monotonic() - started,
                           error=f"timeout after {timeout_s}s")
    finally:
        if register_pid:
            register_pid(proc.pid, False)
    seconds = time.monotonic() - started
    if log_path:
        log_path.write_text(json.dumps({"cmd": cmd[:-1] + ["<message>"], "message": message,
                                        "returncode": proc.returncode, "stdout": stdout,
                                        "stderr": stderr[-4000:]}, indent=1), encoding="utf-8")
        log_path.chmod(0o600)
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return AgentResult(False, stdout, seconds=seconds,
                           error=f"exit {proc.returncode}: {(stderr or stdout)[-500:]}")
    usage = data.get("usage") or {}
    return AgentResult(
        ok=not data.get("is_error") and proc.returncode == 0,
        text=str(data.get("result") or ""),
        usage={k: usage.get(k, 0) for k in ("input_tokens", "output_tokens",
                                             "cache_read_input_tokens",
                                             "cache_creation_input_tokens")},
        cost_usd=float(data.get("total_cost_usd") or 0.0),
        models=list((data.get("modelUsage") or {}).keys()),
        turns=int(data.get("num_turns") or 0),
        seconds=seconds,
        error=None if not data.get("is_error") else str(data.get("result") or data.get("subtype")),
        denials=[{"tool": d.get("tool_name"), "input": str(d.get("tool_input"))[:300]}
                 for d in data.get("permission_denials") or []],
    )


def extract_json_object(text: str) -> dict | None:
    """The last JSON object in a reply (the agents end with one)."""
    decoder = json.JSONDecoder()
    found = None
    for start in [i for i, ch in enumerate(text) if ch == "{"]:
        try:
            value, _ = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            found = value
    return found
