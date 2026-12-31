"""SQLite-backed queue order + history. Survives ComfyUI restarts."""

import json
import sqlite3
from datetime import datetime, timezone

# One statement per entry, executed individually rather than as a single
# multi-statement script — that combined form is a flagged construct for
# registry scanners and buys nothing here.
_TABLES = (
    """CREATE TABLE IF NOT EXISTS queue_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        prompt_id TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        order_index INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        prompt_id TEXT NOT NULL,
        name TEXT NOT NULL,
        thumbnail_path TEXT,
        completed_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS held_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_index INTEGER NOT NULL,
        item_json TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS manual_pause_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        paused INTEGER NOT NULL
    )""",
)

# Columns added after the tables above already shipped (spec §29/§6/#3) —
# CREATE TABLE IF NOT EXISTS never touches a table that already exists, so an
# existing smart_queue.sqlite3 needs these added explicitly or it keeps
# missing them forever.
#
# Spelled out in full rather than composed: table and column names are
# identifiers, which SQLite parameters cannot carry, so the previous version
# had to use f-strings — and every f-string reaching execute() reads as SQL
# injection to a scanner. There are three of them; writing them out is free.
_TABLE_INFO_QUERIES = {
    "queue_items": "PRAGMA table_info(queue_items)",
    "history": "PRAGMA table_info(history)",
}

_MIGRATIONS = (
    ("queue_items", "started_at", "ALTER TABLE queue_items ADD COLUMN started_at TEXT"),
    ("history", "workflow_json", "ALTER TABLE history ADD COLUMN workflow_json TEXT"),
    ("history", "duration_seconds", "ALTER TABLE history ADD COLUMN duration_seconds REAL"),
)


def _migrate_schema(conn: sqlite3.Connection) -> None:
    existing = {
        table: {row[1] for row in conn.execute(query)}
        for table, query in _TABLE_INFO_QUERIES.items()
    }
    for table, column, statement in _MIGRATIONS:
        if column not in existing[table]:
            conn.execute(statement)
    conn.commit()


def init_db(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    for statement in _TABLES:
        conn.execute(statement)
    conn.commit()
    _migrate_schema(conn)
    scrub_held_item_secrets(conn)
    return conn


def add_queue_item(conn: sqlite3.Connection, prompt_id: str, name: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(order_index), -1) + 1 AS next FROM queue_items").fetchone()
    next_index = row["next"]
    cursor = conn.execute(
        "INSERT INTO queue_items (prompt_id, name, status, order_index, created_at) VALUES (?, ?, 'pending', ?, ?)",
        (prompt_id, name, next_index, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    return cursor.lastrowid


def set_queue_item_status(conn: sqlite3.Connection, prompt_id: str, status: str) -> None:
    conn.execute("UPDATE queue_items SET status = ? WHERE prompt_id = ?", (status, prompt_id))
    conn.commit()


def rename_queue_item(conn: sqlite3.Connection, prompt_id: str, name: str) -> None:
    conn.execute("UPDATE queue_items SET name = ? WHERE prompt_id = ?", (name, prompt_id))
    conn.commit()


def list_queue_items(
    conn: sqlite3.Connection,
    name_contains: str | None = None,
) -> list[dict]:
    query = "SELECT * FROM queue_items"
    clauses: list[str] = []
    params: list = []
    if name_contains:
        clauses.append("LOWER(name) LIKE ?")
        params.append(f"%{name_contains.lower()}%")
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY order_index ASC"
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def reorder_queue_items(conn: sqlite3.Connection, ordered_prompt_ids: list[str]) -> None:
    for index, prompt_id in enumerate(ordered_prompt_ids):
        conn.execute("UPDATE queue_items SET order_index = ? WHERE prompt_id = ?", (index, prompt_id))
    conn.commit()


def remove_queue_item(conn: sqlite3.Connection, prompt_id: str) -> None:
    conn.execute("DELETE FROM queue_items WHERE prompt_id = ?", (prompt_id,))
    conn.commit()


def mark_queue_item_started(conn: sqlite3.Connection, prompt_id: str) -> None:
    conn.execute(
        "UPDATE queue_items SET started_at = ? WHERE prompt_id = ?",
        (datetime.now(timezone.utc).isoformat(), prompt_id),
    )
    conn.commit()


def mark_completed(
    conn: sqlite3.Connection,
    prompt_id: str,
    thumbnail_path: str | None = None,
    workflow_json: str | None = None,
) -> None:
    row = conn.execute("SELECT name, started_at FROM queue_items WHERE prompt_id = ?", (prompt_id,)).fetchone()
    name = row["name"] if row else prompt_id
    completed_at = datetime.now(timezone.utc)
    duration_seconds = None
    if row and row["started_at"]:
        started_at = datetime.fromisoformat(row["started_at"])
        duration_seconds = (completed_at - started_at).total_seconds()
    conn.execute(
        "INSERT INTO history (prompt_id, name, thumbnail_path, workflow_json, duration_seconds, completed_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (prompt_id, name, thumbnail_path, workflow_json, duration_seconds, completed_at.isoformat()),
    )
    conn.execute("DELETE FROM queue_items WHERE prompt_id = ?", (prompt_id,))
    conn.commit()


def list_history(
    conn: sqlite3.Connection,
    limit: int = 50,
    name_contains: str | None = None,
) -> list[dict]:
    query = "SELECT * FROM history"
    clauses: list[str] = []
    params: list = []
    if name_contains:
        clauses.append("LOWER(name) LIKE ?")
        params.append(f"%{name_contains.lower()}%")
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY completed_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def recent_job_durations(conn: sqlite3.Connection, limit: int = 20) -> list[float]:
    rows = conn.execute(
        "SELECT duration_seconds FROM history WHERE duration_seconds IS NOT NULL "
        "ORDER BY completed_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [row["duration_seconds"] for row in rows]


def delete_history_older_than(conn: sqlite3.Connection, cutoff_iso: str) -> int:
    cursor = conn.execute("DELETE FROM history WHERE completed_at < ?", (cutoff_iso,))
    conn.commit()
    return cursor.rowcount


def clear_history(conn: sqlite3.Connection) -> int:
    """Empties the panel's history list. Output files on disk are not touched."""
    cursor = conn.execute("DELETE FROM history")
    conn.commit()
    return cursor.rowcount


# ComfyUI's queue tuple is (number, prompt_id, prompt, extra_data,
# outputs_to_execute, sensitive). Element 5 holds the keys server.py
# deliberately keeps out of history and logs (execution.SENSITIVE_EXTRA_DATA_KEYS:
# auth_token_comfy_org, api_key_comfy_org), so it must never reach disk.
# It cannot simply be dropped either: main.py's worker reads item[5] with no
# length guard, so a released five-element tuple would raise IndexError.
# Persist five, restore six with an empty dict in the slot. A job released
# after a restart loses its API-node token, which is the correct trade — the
# user signs in again — and no credential is ever written to the database.
_SENSITIVE_INDEX = 5


def save_held_items(conn: sqlite3.Connection, items: list[tuple]) -> None:
    """Replaces the entire held-items snapshot. Called after every hold/release
    so a crash or restart mid-pause can recover exactly what was in flight."""
    conn.execute("DELETE FROM held_items")
    for index, item in enumerate(items):
        conn.execute(
            "INSERT INTO held_items (order_index, item_json) VALUES (?, ?)",
            (index, json.dumps(list(item)[:_SENSITIVE_INDEX])),
        )
    conn.commit()


def load_held_items(conn: sqlite3.Connection) -> list[tuple]:
    rows = conn.execute("SELECT item_json FROM held_items ORDER BY order_index ASC").fetchall()
    items: list[tuple] = []
    for row in rows:
        fields = json.loads(row["item_json"])[:_SENSITIVE_INDEX]
        # Truncate-then-append rather than pad-if-short: it also neutralises a
        # row written by 0.1.6 or earlier, which did store the real dict here.
        fields.append({})
        items.append(tuple(fields))
    return items


def scrub_held_item_secrets(conn: sqlite3.Connection) -> int:
    """Rewrites any held_items row still carrying the sensitive element, left
    behind by a version that persisted the full tuple. Returns the number of
    rows rewritten. Runs at startup so an upgrade removes the credential
    immediately instead of waiting for the next hold to overwrite it."""
    rows = conn.execute("SELECT id, item_json FROM held_items").fetchall()
    rewritten = 0
    for row in rows:
        fields = json.loads(row["item_json"])
        if len(fields) <= _SENSITIVE_INDEX:
            continue
        conn.execute(
            "UPDATE held_items SET item_json = ? WHERE id = ?",
            (json.dumps(fields[:_SENSITIVE_INDEX]), row["id"]),
        )
        rewritten += 1
    if rewritten:
        conn.commit()
    return rewritten


def save_manual_pause(conn: sqlite3.Connection, paused: bool) -> None:
    """Persists the manual-pause flag so a restart doesn't silently resume a
    queue the user deliberately paused, even when nothing was in flight to
    hold (spec §29 #11) — held_items alone can't cover that case since it's
    only ever non-empty while something was actually queued during the pause."""
    conn.execute(
        "INSERT INTO manual_pause_state (id, paused) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET paused = excluded.paused",
        (int(paused),),
    )
    conn.commit()


def load_manual_pause(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT paused FROM manual_pause_state WHERE id = 1").fetchone()
    return bool(row["paused"]) if row else False
