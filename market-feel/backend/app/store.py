from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from app.domain import DistributionResponse, MarketFeelSnapshot


class SnapshotStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._bootstrap()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _bootstrap(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    trade_date TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    is_final INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    distribution_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_as_of ON snapshots(as_of DESC)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_date ON snapshots(trade_date, is_final)")

    def save(self, snapshot: MarketFeelSnapshot, distribution_bps: list[int]) -> MarketFeelSnapshot:
        payload = snapshot.model_dump_json()
        distribution = json.dumps(distribution_bps, separators=(",", ":"))
        with self._lock, self._connect() as connection:
            existing_final = connection.execute(
                "SELECT payload_json FROM snapshots WHERE trade_date=? AND is_final=1 LIMIT 1",
                (snapshot.trade_date,),
            ).fetchone()
            if existing_final is not None:
                return MarketFeelSnapshot.model_validate_json(existing_final["payload_json"])
            connection.execute(
                """
                INSERT INTO snapshots(snapshot_id, trade_date, as_of, is_final, payload_json, distribution_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_id) DO UPDATE SET
                    payload_json=excluded.payload_json,
                    distribution_json=excluded.distribution_json,
                    is_final=excluded.is_final
                """,
                (
                    snapshot.snapshot_id,
                    snapshot.trade_date,
                    snapshot.as_of.isoformat(),
                    int(snapshot.final),
                    payload,
                    distribution,
                ),
            )
        return snapshot

    def latest(self) -> MarketFeelSnapshot | None:
        with self._connect() as connection:
            row = connection.execute("SELECT payload_json FROM snapshots ORDER BY as_of DESC LIMIT 1").fetchone()
        return MarketFeelSnapshot.model_validate_json(row["payload_json"]) if row else None

    def get(self, snapshot_id: str) -> MarketFeelSnapshot | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM snapshots WHERE snapshot_id=?",
                (snapshot_id,),
            ).fetchone()
        return MarketFeelSnapshot.model_validate_json(row["payload_json"]) if row else None

    def distribution(self, snapshot_id: str) -> DistributionResponse | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT distribution_json FROM snapshots WHERE snapshot_id=?",
                (snapshot_id,),
            ).fetchone()
        if not row:
            return None
        values = json.loads(row["distribution_json"])
        return DistributionResponse(snapshot_id=snapshot_id, sample_count=len(values), return_bps=values)

    def history(self, limit: int = 30) -> list[MarketFeelSnapshot]:
        size = max(1, min(int(limit), 365))
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT s.payload_json
                FROM snapshots AS s
                WHERE s.rowid = (
                    SELECT s2.rowid
                    FROM snapshots AS s2
                    WHERE s2.trade_date = s.trade_date
                    ORDER BY s2.is_final DESC, s2.as_of DESC
                    LIMIT 1
                )
                ORDER BY s.trade_date DESC
                LIMIT ?
                """,
                (size,),
            ).fetchall()
        return [MarketFeelSnapshot.model_validate_json(row["payload_json"]) for row in rows]
