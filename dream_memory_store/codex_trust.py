"""Codex hook trust: which dms hooks Codex will run, and trusting them.

Codex runs a hook from ``hooks.json`` only once it is trusted: ``config.toml`` holds
``[hooks.state."<key>"] trusted_hash`` for it. A new or changed hook entry (after
``dms install --codex``) is ``untrusted`` or ``modified`` and is skipped silently by
``codex exec``. This module talks to ``codex app-server`` over JSON-RPC on standard
input and output, as the Codex app does: ``hooks/list`` reports each hook's
``trustStatus`` and ``currentHash``, and ``config/batchWrite`` records a trusted hash.

Only hooks that dms wrote (``is_own_command``) are listed or trusted; other hooks stay as
they are.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

from .install import is_own_command

UNTRUSTED = ("untrusted", "modified")


class CodexError(RuntimeError):
    pass


def codex_binary() -> str | None:
    return os.environ.get("DMS_CODEX_BIN") or shutil.which("codex")


class AppServer:
    """A short-lived ``codex app-server`` process; use as a context manager."""

    def __init__(self, binary: str, cwd: Path, timeout: float = 30.0):
        self.binary, self.cwd, self.timeout = binary, cwd, timeout
        self.proc: subprocess.Popen | None = None
        self.next_id = 0

    def __enter__(self) -> AppServer:
        self.proc = subprocess.Popen([self.binary, "app-server"], cwd=self.cwd, text=True,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
        self.request("initialize", {"clientInfo": {"name": "dream-memory-store",
                                                   "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "initialized"})
        return self

    def __exit__(self, *exc) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def _send(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict) -> dict:
        self.next_id += 1
        wanted = self.next_id
        self._send({"jsonrpc": "2.0", "id": wanted, "method": method, "params": params})
        timer = threading.Timer(self.timeout, self.proc.kill)
        timer.start()
        try:
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    raise CodexError(f"codex app-server ended during {method}")
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if message.get("id") == wanted:
                    if "error" in message:
                        raise CodexError(f"{method}: {message['error']}")
                    return message.get("result") or {}
        finally:
            timer.cancel()


def dms_hooks(server, cwd: Path) -> list[dict]:
    """The hooks dms wrote, as Codex sees them for ``cwd``: key, event, command,
    trustStatus and currentHash."""
    result = server.request("hooks/list", {"cwds": [str(cwd)]})
    found = []
    for entry in result.get("data") or []:
        for hook in entry.get("hooks") or []:
            if is_own_command(hook.get("command")):
                found.append({k: hook.get(k) for k in ("key", "eventName", "command",
                                                       "trustStatus", "currentHash")})
    return found


def trust(server, hooks: list[dict]) -> list[str]:
    """Record the current hash of every untrusted or modified hook in ``hooks`` as trusted;
    returns their keys."""
    todo = [h for h in hooks if h["trustStatus"] in UNTRUSTED and h.get("currentHash")]
    if todo:
        edits = [{"keyPath": f"hooks.state.{json.dumps(h['key'])}.trusted_hash",
                  "mergeStrategy": "replace", "value": h["currentHash"]} for h in todo]
        server.request("config/batchWrite", {"edits": edits, "reloadUserConfig": True})
    return [h["key"] for h in todo]


def open_server(cwd: Path | None = None, binary: str | None = None) -> AppServer:
    binary = binary or codex_binary()
    if not binary:
        raise CodexError("codex CLI not found; install Codex or set DMS_CODEX_BIN")
    return AppServer(binary, Path(cwd or Path.home()))


def codex_hooks_file() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks.json"


def has_dms_hooks(hooks_file: Path) -> bool:
    """Whether a Codex ``hooks.json`` holds a hook dms wrote."""
    try:
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    for groups in ((data.get("hooks") or {}) if isinstance(data, dict) else {}).values():
        for group in groups or []:
            for handler in (group.get("hooks") or []) if isinstance(group, dict) else []:
                if isinstance(handler, dict) and is_own_command(handler.get("command")):
                    return True
    return False


def status(cwd: Path | None = None, server_factory=open_server) -> list[dict]:
    cwd = Path(cwd or Path.home())
    with server_factory(cwd) as server:
        return dms_hooks(server, cwd)


def trust_dms_hooks(cwd: Path | None = None, server_factory=open_server) -> dict:
    """Trust the dms hooks Codex lists for ``cwd``: ``{"trusted": [keys], "hooks": [...]}``
    with each hook's status after the change."""
    cwd = Path(cwd or Path.home())
    with server_factory(cwd) as server:
        trusted = trust(server, dms_hooks(server, cwd))
        hooks = dms_hooks(server, cwd)
    return {"trusted": trusted, "hooks": hooks}
