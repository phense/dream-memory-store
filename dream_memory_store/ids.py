"""Identifiers shaped like the Managed Agents ones (``memstore_01...``, ``drm_01...``)."""

from __future__ import annotations

import secrets
import string
from datetime import UTC, datetime

_ALPHABET = string.ascii_letters + string.digits

STORE = "memstore"
MEMORY = "mem"
VERSION = "memver"
SESSION = "sesn"
DREAM = "drm"
CHANGE = "memchg"


def new_id(prefix: str) -> str:
    return f"{prefix}_01" + "".join(secrets.choice(_ALPHABET) for _ in range(22))


def now() -> str:
    """Current time as ISO 8601 in UTC with seconds precision."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
