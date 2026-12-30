"""Account-local saved screens, immutable scans and observed data versions."""
from __future__ import annotations

import json
import time
import uuid

from app.storage.stock_picker_agent_store import _conn


def init_db() -> None:
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS stock_screen (
            id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, definition TEXT NOT NULL,
            updated_at REAL NOT NULL, scheduled INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS stock_screen_owner ON stock_screen(user_id, updated_at DESC);
        CREATE TABLE IF NOT EXISTS stock_screen_run (
            id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, screen_id TEXT NOT NULL,
            created_at REAL NOT NULL, scheduled_day TEXT, result TEXT NOT NULL,
            UNIQUE(user_id, screen_id, scheduled_day)
        );
        CREATE INDEX IF NOT EXISTS stock_screen_runs ON stock_screen_run(user_id, screen_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS stock_screen_days ON stock_screen_run(user_id, created_at DESC);
        CREATE TABLE IF NOT EXISTS stock_screen_evidence (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, symbol TEXT NOT NULL,
            kind TEXT NOT NULL, observed_at REAL NOT NULL, payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS stock_screen_observed
        ON stock_screen_evidence(user_id,symbol,kind,observed_at DESC);
        """)


def _screen(row):
    return {"id": row["id"], "definition": json.loads(row["definition"]), "updated_at": row["updated_at"]}


def screens(user_id: int) -> list[dict]:
    init_db()
    with _conn() as db:
        return [_screen(r) for r in db.execute(
            "SELECT * FROM stock_screen WHERE user_id=? ORDER BY updated_at DESC", (user_id,))]


def get_screen(user_id: int, screen_id: str) -> dict:
    init_db()
    with _conn() as db:
        row = db.execute("SELECT * FROM stock_screen WHERE user_id=? AND id=?", (user_id, screen_id)).fetchone()
    if not row:
        raise KeyError("筛选方案不存在")
    return _screen(row)


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def save(user_id: int, definition: dict, screen_id: str | None = None) -> dict:
    init_db()
    now = time.time()
    fields = (_encode(definition), now, int(definition["scheduled"]), user_id)
    with _conn() as db:
        if not screen_id:
            screen_id = str(uuid.uuid4())
            db.execute("INSERT INTO stock_screen(definition,updated_at,scheduled,user_id,id) VALUES (?,?,?,?,?)",
                       (*fields, screen_id))
        else:
            cursor = db.execute("UPDATE stock_screen SET definition=?,updated_at=?,scheduled=? WHERE user_id=? AND id=?",
                                (*fields, screen_id))
            if not cursor.rowcount:
                raise KeyError("筛选方案不存在")
    return {"id": screen_id, "definition": definition, "updated_at": now}


def delete(user_id: int, screen_id: str):
    init_db()
    with _conn() as db:
        if not db.execute("DELETE FROM stock_screen WHERE user_id=? AND id=?", (user_id, screen_id)).rowcount:
            raise KeyError("筛选方案不存在")
        db.execute("DELETE FROM stock_screen_run WHERE user_id=? AND screen_id=?", (user_id, screen_id))


def pending(day: str) -> list[tuple[int, dict]]:
    init_db()
    with _conn() as db:
        return [(r["user_id"], _screen(r)) for r in db.execute("""
            SELECT s.* FROM stock_screen s WHERE scheduled=1 AND NOT EXISTS
            (SELECT 1 FROM stock_screen_run r WHERE r.user_id=s.user_id AND r.screen_id=s.id AND r.scheduled_day=?)
            ORDER BY updated_at
        """, (day,))]


def runs(user_id: int, screen_id: str, limit: int = 100) -> list[dict]:
    return list(iter_runs(user_id, screen_id, limit))


def iter_runs(user_id: int, screen_id: str, limit: int = 100):
    """Read scans one at a time. Each snapshot may include the entire local universe."""
    init_db()
    with _conn() as db:
        for row in db.execute("""
            SELECT result FROM stock_screen_run WHERE user_id=? AND screen_id=?
            ORDER BY created_at DESC LIMIT ?
        """, (user_id, screen_id, min(max(1, int(limit)), 365))):
            yield json.loads(row["result"])


def changes(user_id: int, start: float, end: float):
    init_db()
    with _conn() as db:
        for row in db.execute("""
            SELECT screen_id, created_at, json_extract(result, '$.definition.name') AS name,
                   json_extract(result, '$.entered') AS entered, json_extract(result, '$.exited') AS exited
            FROM stock_screen_run WHERE user_id=? AND created_at>=? AND created_at<? ORDER BY created_at DESC
        """, (user_id, start, end)):
            yield {**dict(row), "entered": json.loads(row["entered"]), "exited": json.loads(row["exited"])}


def record(user_id: int, screen: dict, result: dict) -> dict:
    with _conn() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT updated_at FROM stock_screen WHERE user_id=? AND id=?",
                             (user_id, screen["id"])).fetchone()
        if not current or current["updated_at"] != screen["updated_at"]:
            raise ValueError("扫描期间方案已变更，请重新扫描")
        prior = db.execute("""
            SELECT result FROM stock_screen_run WHERE user_id=? AND screen_id=? ORDER BY created_at DESC LIMIT 1
        """, (user_id, screen["id"])).fetchone()
        previous = json.loads(prior["result"]) if prior else None
        # A new filter or pool starts a new baseline. Unknown data is neither a hit nor a confirmed exit.
        baseline = not previous or any(previous["definition"][k] != screen["definition"][k]
                                       for k in ("conditions", "mode", "pool"))
        before = set() if baseline else set(previous["last_selected"])
        selected = {r["symbol"] for r in result["rows"] if r["status"] == "selected"}
        missing = {r["symbol"] for r in result["rows"] if r["status"] == "missing"}
        result.update(id=str(uuid.uuid4()), screen_id=screen["id"], definition=screen["definition"],
                      entered=[] if baseline else sorted(selected - before), exited=sorted(before - selected - missing),
                      last_selected=sorted(selected | (before & missing)), baseline=baseline)
        db.execute("INSERT INTO stock_screen_run VALUES (?,?,?,?,?,?)",
                   (result["id"], user_id, screen["id"], result["created_at"], result["scheduled_day"], _encode(result)))
    return result


def save_evidence(user_id: int, symbol: str, updates: dict, observed_at: float):
    init_db()
    with _conn() as db:
        db.executemany("""INSERT INTO stock_screen_evidence(user_id,symbol,kind,observed_at,payload)
                       VALUES(?,?,?,?,?)""", [(user_id, symbol, k, observed_at, _encode(v)) for k, v in updates.items()])


_TRANSIENT = {"failed", "limited", "network", "timeout", "gateway", "not_found"}


def _observation(row):
    return {"observed_at": row["observed_at"], "revision_id": row["id"], **json.loads(row["payload"])}


def evidence(user_id: int, cutoff: float, symbol: str | None = None) -> dict[str, dict]:
    init_db()
    clause = " AND symbol=?" if symbol else ""
    params = (user_id, cutoff, symbol) if symbol else (user_id, cutoff)
    with _conn() as db:
        cursor = db.execute(f"""
            SELECT * FROM stock_screen_evidence WHERE id IN (
              SELECT id FROM (
                SELECT id, ROW_NUMBER() OVER (PARTITION BY symbol,kind ORDER BY observed_at DESC, id DESC) AS pos
                FROM stock_screen_evidence WHERE user_id=? AND observed_at<=?{clause}
              ) WHERE pos=1
            )
        """, params)
        out = {}
        for row in cursor:
            document = _observation(row)
            if document["status"] in _TRANSIENT:
                # A transport failure is a separate attempt, never a new timestamp
                # for the last good observation. Never cross a denial or a true empty response.
                prior = db.execute("""
                    SELECT id, observed_at, payload FROM stock_screen_evidence
                    WHERE user_id=? AND symbol=? AND kind=? AND observed_at<=? AND id!=?
                    ORDER BY observed_at DESC, id DESC
                """, (user_id, row["symbol"], row["kind"], cutoff, row["id"]))
                for old in prior:
                    saved = _observation(old)
                    if saved["status"] in _TRANSIENT:
                        continue
                    if saved["status"] == "ok":
                        document = {**saved, "refresh_error": document["status"],
                                    "last_attempt_at": document["observed_at"]}
                    break
            out.setdefault(row["symbol"], {})[row["kind"]] = document
        return out
