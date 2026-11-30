"""SQLite records for stores, memories, versions, sessions and dreams."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
create table if not exists stores(
    id text primary key,
    name text not null,
    slug text not null unique,
    description text not null default '',
    metadata text not null default '{}',
    created_at text not null,
    updated_at text not null,
    archived_at text
);
create table if not exists memories(
    id text primary key,
    store_id text not null references stores(id) on delete cascade,
    path text not null,
    content_sha256 text not null,
    size integer not null,
    created_at text not null,
    updated_at text not null,
    deleted_at text
);
create unique index if not exists memories_live_path
    on memories(store_id, path) where deleted_at is null;
create table if not exists versions(
    id text primary key,
    store_id text not null references stores(id) on delete cascade,
    memory_id text not null,
    path text not null,
    operation text not null,
    content text,
    content_sha256 text,
    size integer not null default 0,
    actor text not null,
    created_at text not null,
    redacted_at text
);
create table if not exists changes(
    id text primary key,
    store_id text not null references stores(id) on delete cascade,
    actor text not null,
    subject text not null,
    body text not null default '',
    created_at text not null,
    commit_sha text
);
create index if not exists changes_by_store on changes(store_id, created_at);
create index if not exists versions_by_memory on versions(store_id, memory_id, created_at);
create table if not exists sessions(
    id text primary key,
    source text not null,
    external_id text not null,
    title text not null default '',
    agent text not null default '',
    model text not null default '',
    project text not null default '',
    origin text not null default '',
    created_at text not null,
    updated_at text not null,
    imported_at text not null,
    size integer not null,
    digest text not null,
    metadata text not null default '{}',
    unique(source, external_id)
);
create table if not exists dreams(
    id text primary key,
    status text not null,
    inputs text not null,
    outputs text not null default '[]',
    model text not null,
    instructions text not null default '',
    options text not null default '{}',
    session_id text,
    created_at text not null,
    started_at text,
    ended_at text,
    archived_at text,
    usage text not null default '{}',
    report text not null default '{}',
    error text,
    pid integer
);
"""


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=60, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma journal_mode=wal")
    conn.execute("pragma foreign_keys=on")
    conn.execute("pragma busy_timeout=60000")
    conn.executescript(SCHEMA)
    columns = {r[1] for r in conn.execute("pragma table_info(versions)")}
    if "change_id" not in columns:  # databases from before git history
        conn.execute("alter table versions add column change_id text")
    return conn


def row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    out = dict(r)
    for key in ("metadata", "inputs", "outputs", "options", "usage", "report"):
        if key in out and isinstance(out[key], str):
            try:
                out[key] = json.loads(out[key])
            except json.JSONDecodeError:
                pass
    if "error" in out and isinstance(out["error"], str):
        try:
            out["error"] = json.loads(out["error"])
        except json.JSONDecodeError:
            pass
    return out
