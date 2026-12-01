"""Routes: which stores a session gets, chosen by the project it runs in.

A single set of user-wide hooks serves every project, so the hook has to decide at session
start which stores to mount. ``DMS_HOME/mounts.json`` holds that decision:

.. code-block:: json

    {
      "default": ["general:read_only"],
      "routes": [
        {"project": "Claude/ops-agent",
         "stores": ["ops:read_write:/_pinned.md", "general"]}
      ]
    }

Each entry in ``stores`` is a mount argument as on the command line
(``store[:read_only|read_write[:preload-path]]``). ``project`` matches a session's working
directory when it appears there as whole path segments: ``Claude/ops-agent`` matches
``/home/you/Claude/ops-agent`` and ``/home/you/Claude/ops-agent/src``, but not
``/home/you/Claude/ops-agent-old``. When several routes match, the longest ``project`` wins,
so a subfolder can get its own stores. A directory no route matches gets ``default``; an
empty or missing ``default`` mounts nothing there.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

ROUTES_FILE = "mounts.json"


@dataclass
class Route:
    project: str
    stores: list[str]


@dataclass
class Routes:
    routes: list[Route] = field(default_factory=list)
    default: list[str] = field(default_factory=list)

    def select(self, cwd: str | Path | None) -> list[str]:
        """The mount arguments for a session in ``cwd`` (the default when nothing matches)."""
        best: Route | None = None
        if cwd:
            path = "/" + Path(cwd).expanduser().as_posix().strip("/") + "/"
            for route in self.routes:
                needle = "/" + route.project.strip("/") + "/"
                if needle != "//" and needle in path:
                    if best is None or len(route.project.strip("/")) > len(best.project.strip("/")):
                        best = route
        return list(best.stores if best else self.default)

    def all_specs(self) -> list[str]:
        """Every mount argument in the file: the default and all routes, in order."""
        specs = list(self.default)
        for route in self.routes:
            specs += route.stores
        return specs


def routes_path(home: Path) -> Path:
    return Path(home) / ROUTES_FILE


def parse(data: object, source: str = ROUTES_FILE) -> Routes:
    if not isinstance(data, dict):
        raise ValueError(f"{source} must hold a JSON object")

    def specs(value: object, where: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            raise ValueError(f"{source}: {where} must be a list of mount arguments")
        if len(value) > 8:
            raise ValueError(f"{source}: {where} has more than 8 stores")
        return list(value)

    routes = []
    raw = data.get("routes") or []
    if not isinstance(raw, list):
        raise ValueError(f"{source}: routes must be a list")
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict) or not isinstance(entry.get("project"), str) \
                or not entry["project"].strip("/"):
            raise ValueError(f"{source}: routes[{i}] needs a non-empty project")
        routes.append(Route(entry["project"], specs(entry.get("stores"), f"routes[{i}].stores")))
    return Routes(routes=routes, default=specs(data.get("default"), "default"))


def load(home: Path) -> Routes:
    """The routes of ``home``; a missing file means no routes and an empty default."""
    path = routes_path(home)
    if not path.exists():
        return Routes()
    return parse(json.loads(path.read_text(encoding="utf-8")), str(path))
