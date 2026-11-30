"""``dms install --claude``: write the hooks and permissions for mounted stores into a
Claude Code ``settings.json``.

What it writes, for the stores given with ``--store``:

- a ``SessionStart`` hook running ``dms hook claude-session-start`` for all of them,
- a ``Stop`` hook running ``dms hook claude-commit`` for the ``read_write`` ones,
- the rules of ``claude_permissions``: ``additionalDirectories``, ``allow`` and ``deny``.

The merge keeps every foreign key, hook and rule. Its own entries are recognised by content,
so a second run replaces them instead of adding copies, and ``--uninstall`` removes only
them: hook handlers whose command runs ``dms`` or ``dream_memory_store`` with
``hook claude-session-start`` or ``hook claude-commit``, and permission entries that point
into this home's ``memory/`` directory. Before a change, the old file is copied to
``settings.json.dms-backup-<UTC time>``.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from .config import Paths, builtin_home
from .mount import Mount, claude_permissions
from .store import Stores

HOOK_RE = re.compile(r"\bhook\s+claude-(session-start|commit)\b")
PERMISSION_KEYS = ("additionalDirectories", "allow", "deny")


def is_own_command(command: object) -> bool:
    """A hook command this tool wrote: ``dms`` (or the module) running one of its hooks."""
    text = str(command or "")
    return bool(HOOK_RE.search(text)) and ("dms" in text or "dream_memory_store" in text)


def dms_command(home: Path, *, argv0: str | None = None,
                executable: str | None = None) -> list[str]:
    """How a hook calls this installation, independent of the hook's PATH or virtualenv.

    The absolute path of the running ``dms`` script; when started otherwise (``python -m``),
    the absolute interpreter with ``-m dream_memory_store``. ``--home`` is added when the
    data directory is not the built-in default, because hooks do not see ``DMS_HOME``."""
    script = Path(sys.argv[0] if argv0 is None else argv0)
    if script.name == "dms" and script.is_file():
        base = [str(script.absolute())]
    else:
        base = [str(Path(sys.executable if executable is None else executable).absolute()),
                "-m", "dream_memory_store"]
    if Path(home).resolve() != builtin_home().resolve():
        base += ["--home", str(Path(home).resolve())]
    return base


def mount_spec(mount: Mount) -> str:
    spec = f"{mount.store}:{mount.access}"
    return spec + (f":{mount.preload}" if mount.preload else "")


def hook_commands(base: list[str], mounts: list[Mount]) -> dict[str, str | None]:
    def command(kind: str, selected: list[Mount]) -> str:
        args = [*base, "hook", kind]
        for m in selected:
            args += ["--store", mount_spec(m)]
        return shlex.join(args)

    writable = [m for m in mounts if m.access == "read_write"]
    return {"SessionStart": command("claude-session-start", mounts),
            "Stop": command("claude-commit", writable) if writable else None}


def _own_permission(entry: object, root: str) -> bool:
    text = str(entry)
    return text == root or text.startswith(root + "/") or f"/{root}/" in text


def strip_own(data: dict, memory_root: Path) -> dict:
    """A copy of ``data`` without this tool's hooks and permission entries."""
    if not isinstance(data, dict):
        raise ValueError("Claude settings must be a JSON object")
    result = deepcopy(data)
    hooks = result.get("hooks")
    if hooks is not None:
        if not isinstance(hooks, dict):
            raise ValueError("Claude settings 'hooks' must be an object")
        for event in list(hooks):
            entries = hooks[event]
            if not isinstance(entries, list):
                raise ValueError(f"Claude settings hooks {event!r} must be an array")
            kept_entries = []
            for entry in entries:
                if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                    handlers = [h for h in entry["hooks"]
                                if not (isinstance(h, dict) and is_own_command(h.get("command")))]
                    if not handlers and entry["hooks"]:
                        continue  # the entry held only our handlers
                    entry = {**entry, "hooks": handlers}
                kept_entries.append(entry)
            if kept_entries or not entries:
                hooks[event] = kept_entries
            else:
                del hooks[event]
        if not hooks and data.get("hooks"):
            del result["hooks"]
    permissions = result.get("permissions")
    if permissions is not None:
        if not isinstance(permissions, dict):
            raise ValueError("Claude settings 'permissions' must be an object")
        root = memory_root.resolve().as_posix()
        for key in PERMISSION_KEYS:
            values = permissions.get(key)
            if isinstance(values, list):
                kept = [v for v in values if not _own_permission(v, root)]
                if kept or not values:
                    permissions[key] = kept
                else:
                    del permissions[key]  # it held only our entries
        if not permissions and data.get("permissions"):
            del result["permissions"]
    return result


def merge(data: dict, commands: dict[str, str | None], rules: dict,
          memory_root: Path) -> dict:
    """``data`` with this tool's previous entries replaced by ``commands`` and ``rules``."""
    result = strip_own(data, memory_root)
    hooks = result.setdefault("hooks", {})
    for event, command in commands.items():
        if command:
            hooks.setdefault(event, []).append(
                {"hooks": [{"type": "command", "command": command}]})
    for key in PERMISSION_KEYS:
        if not rules["permissions"][key]:
            continue  # no empty lists that an uninstall would leave behind
        current = result.setdefault("permissions", {}).setdefault(key, [])
        if not isinstance(current, list):
            raise ValueError(f"Claude settings permissions.{key} must be an array")
        for value in rules["permissions"][key]:
            if value not in current:
                current.append(value)
    return result


def settings_path(scope: str, project_dir: str | None = None,
                  settings: str | None = None) -> Path:
    if settings:
        return Path(settings).expanduser()
    if scope == "project":
        return Path(project_dir or os.getcwd()).expanduser() / ".claude" / "settings.json"
    return Path.home() / ".claude" / "settings.json"


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not hold a JSON object")
    return data


def _write(path: Path, data: dict) -> Path | None:
    """Write ``data``; returns the backup of the previous file, if there was one."""
    backup = None
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        backup = path.with_name(f"{path.name}.dms-backup-{stamp}")
        shutil.copy2(path, backup)
    tmp = path.with_name(f".{path.name}.dms-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if path.exists():
        tmp.chmod(path.stat().st_mode & 0o777)
    os.replace(tmp, path)
    return backup


def install_claude(paths: Paths, stores: Stores, mounts: list[Mount], *, settings: Path,
                   uninstall: bool = False, dry_run: bool = False,
                   base: list[str] | None = None) -> dict:
    """Merge (or with ``uninstall`` remove) the hooks and permissions in ``settings``."""
    before = _read(settings)
    warnings: list[str] = []
    if uninstall:
        commands: dict[str, str | None] = {}
        after = strip_own(before, paths.memory_root)
        rules = None
    else:
        if not mounts:
            raise ValueError("give at least one --store (or --uninstall)")
        if len(mounts) > 8:
            raise ValueError("at most 8 memory stores per session")
        rules = claude_permissions(stores, mounts)  # also checks that every store exists
        commands = hook_commands(base or dms_command(paths.home), mounts)
        after = merge(before, commands, rules, paths.memory_root)
        for m in mounts:
            if m.access == "read_write" and stores.is_protected(m.store):
                slug = stores.get(m.store)["slug"]
                warnings.append(f"store {slug} is protected; run `dms store protect {slug}"
                                f" --writable` so the session can write to it")
    changed = after != before
    backup = None
    if changed and not dry_run:
        backup = _write(settings, after)
    result: dict = {"settings": str(settings), "action": "uninstall" if uninstall else "install",
                    "changed": changed, "dry_run": dry_run,
                    "backup": str(backup) if backup else None}
    if not uninstall:
        result["hooks"] = {k: v for k, v in commands.items() if v}
        result["permissions"] = rules["permissions"]
    if dry_run:
        result["would_write"] = after
    if warnings:
        result["warnings"] = warnings
    return result
