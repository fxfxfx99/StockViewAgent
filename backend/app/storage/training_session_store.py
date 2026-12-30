"""Private practice sessions. Only a successful version check can reveal another bar."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from app.config import settings
from app.storage import sqlite_bootstrap

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    user_id INTEGER NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL,
    updated_at TEXT NOT NULL, summary TEXT NOT NULL, market TEXT NOT NULL,
    state TEXT, PRIMARY KEY(user_id, id)
);
CREATE INDEX IF NOT EXISTS recent_training ON sessions(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS decisions (
    user_id INTEGER NOT NULL, session_id TEXT NOT NULL, step INTEGER NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(user_id, session_id, step)
);
"""


class SessionNotFound(Exception):
    pass


class SessionConflict(Exception):
    pass


def _connection():
    return sqlite_bootstrap.connection(settings.data_dir / "training_sessions.sqlite3", _SCHEMA)


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def create(user_id, summary, market):
    session_id = uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    with _connection() as db:
        db.execute("INSERT INTO sessions VALUES(?,?,0,?,?,?,NULL)",
                   (user_id, session_id, now, _encode(summary), _encode(market)))
    return session_id


def _summary(row):
    return {**json.loads(row["summary"]), "id": row["id"], "version": row["version"],
            "updated_at": row["updated_at"]}


def list_summaries(user_id):
    with _connection() as db:
        return [_summary(row) for row in db.execute(
            "SELECT id, version, updated_at, summary FROM sessions WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,))]


def load(user_id, session_id):
    with _connection() as db:
        db.execute("BEGIN")
        row = db.execute("SELECT * FROM sessions WHERE user_id=? AND id=?", (user_id, session_id)).fetchone()
        if row is None:
            raise SessionNotFound
        events = [json.loads(event[0]) for event in db.execute(
            "SELECT payload FROM decisions WHERE user_id=? AND session_id=? ORDER BY step",
            (user_id, session_id))]
        return (_summary(row), json.loads(row["market"]), json.loads(row["state"]) if row["state"] else None, events)


def commit(user_id, summary, state, event):
    """Compare-and-swap so concurrent submits cannot double fill or overwrite a finish."""
    now = datetime.now(timezone.utc).isoformat()
    fields = {k: v for k, v in summary.items() if k not in {"id", "version", "updated_at"}}
    with _connection() as db:
        changed = db.execute(
            """UPDATE sessions SET version=version+1, updated_at=?, summary=?, state=?
               WHERE user_id=? AND id=? AND version=?""",
            (now, _encode(fields), _encode(state), user_id, summary["id"], summary["version"]))
        if not changed.rowcount:
            raise SessionConflict
        if event:
            db.execute("INSERT INTO decisions VALUES(?,?,?,?)",
                       (user_id, summary["id"], event["step"], _encode(event)))
    return {**summary, "version": summary["version"] + 1, "updated_at": now}
