"""Long-lived public OHLCV library. Each entry is one complete Shanghai session.

The coverage index contains contiguous runs of usable trading days. Incomplete
minute days split a run and cannot silently become a synthetic overnight gap.
Only market fields cross into this shared store, never users' research or notes.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
import json
import math
import random
import time
import zlib

from app.config import settings
from app.services.market_time import SHANGHAI_TZ, market_timestamp
from app.storage import sqlite_bootstrap

INTERVALS = {"1d": (60, (20, 60, 120)), "5m": (2, (1, 2, 5))}
_MINUTES = tuple(range(575, 691, 5)) + tuple(range(785, 901, 5))
_SCHEMA = """
CREATE TABLE IF NOT EXISTS market_days(
    symbol TEXT, interval TEXT, day TEXT, source TEXT, bars BLOB,
    PRIMARY KEY(symbol,interval,day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS market_runs(
    symbol TEXT, interval TEXT, first_day TEXT, last_day TEXT, days INTEGER,
    PRIMARY KEY(symbol,interval,first_day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS collection_state(
    symbol TEXT, interval TEXT, name TEXT NOT NULL DEFAULT '',
    updated REAL, error TEXT, next_end TEXT, target TEXT, requested REAL,
    PRIMARY KEY(symbol,interval)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS training_pending ON collection_state(interval,requested)
    WHERE requested IS NOT NULL;
"""


def path():
    return settings.data_dir / "training_history.sqlite3"


def connection():
    return sqlite_bootstrap.connection(path(), _SCHEMA)


def last_complete_date():
    now = datetime.now(SHANGHAI_TZ)
    return now.date() if (now.hour, now.minute) >= (16, 30) else now.date() - timedelta(days=1)


def _finite(value):
    return type(value) in {int, float} and math.isfinite(value)


def prepare(interval, candles):
    """Validate before opening the write transaction. Return complete days and known gaps."""
    minute = interval == "5m"
    if interval not in INTERVALS or not candles:
        raise ValueError("未获取到可用的历史 K 线")
    latest = last_complete_date()
    groups = defaultdict(dict)
    previous = -1
    for raw in candles:
        stamp = raw.get("t")
        if not _finite(stamp) or int(stamp) != stamp or stamp <= previous:
            raise ValueError("训练行情时间戳无效、重复或顺序错误")
        previous = stamp
        try:
            at = datetime.fromtimestamp(stamp, SHANGHAI_TZ)
        except (OSError, ValueError, OverflowError):
            raise ValueError("训练行情时间戳超出范围") from None
        if at.date() > latest or at.weekday() >= 5:
            continue
        if at.second or (minute and at.hour * 60 + at.minute not in _MINUTES):
            raise ValueError("分钟行情时间不在交易时段")
        if any(not _finite(raw.get(key)) for key in ("o", "h", "l", "c", "v")):
            raise ValueError("训练行情存在无效数值")
        o, h, low, c, v = (raw[key] for key in ("o", "h", "l", "c", "v"))
        if low <= 0 or not low <= min(o, c) <= max(o, c) <= h or v < 0:
            raise ValueError("训练行情价格或成交量异常")
        day = at.date().isoformat()
        if not minute and v == 0:
            continue
        if not minute and day in groups:
            raise ValueError("同一交易日存在多根日线")
        bar = {"o": o, "h": h, "l": low, "c": c, "v": v}
        for key in ("amount", "pre_close", "limit_up", "limit_down", "turnover_rate"):
            if _finite(raw.get(key)) and raw[key] >= 0:
                bar[key] = raw[key]
        for key in ("st", "is_st", "no_price_limit", "tradable", "suspended"):
            if type(raw.get(key)) is bool:
                bar[key] = raw[key]
        groups[day][at.hour * 60 + at.minute] = bar
    result = {}
    for day, values in groups.items():
        if minute and (len(values) != 48 or not any(bar["v"] for bar in values.values())):
            result[day] = None
        else:
            result[day] = zlib.compress(json.dumps(list(values.values()), separators=(",", ":")).encode())
    if not any(result.values()):
        raise ValueError("该区间缺少完整交易日")
    return result


def _reindex(db, symbol, interval):
    args = symbol, interval
    db.execute("DELETE FROM market_runs WHERE symbol=? AND interval=?", args)
    runs = []
    current = None
    previous = None
    for day, valid in db.execute(
        "SELECT day,bars IS NOT NULL FROM market_days WHERE symbol=? AND interval=? ORDER BY day", args
    ):
        today = date.fromisoformat(day)
        if previous:
            # Without a verified exchange calendar we split minute windows at
            # any missing weekday, even a possible holiday. Daily exercises use
            # observed trading dates but cannot bridge disjoint old backfills.
            max_gap = (3 if previous.weekday() == 4 else 1) if interval == "5m" else 14
            if (today - previous).days > max_gap:
                current = None
        previous = today
        if not valid:
            current = None
        elif current is None:
            current = [symbol, interval, day, day, 1]
            runs.append(current)
        else:
            current[3] = day
            current[4] += 1
    db.executemany("INSERT INTO market_runs VALUES(?,?,?,?,?)", runs)


def save_bars(symbol, interval, candles, *, name="", source="fixture"):
    return save_days(symbol, interval, prepare(interval, candles), name=name, source=source)


def save_days(symbol, interval, days, *, name, source):
    """A truncated or empty upstream response must never erase a good day."""
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        before = db.execute("SELECT sum(days) FROM market_runs WHERE symbol=? AND interval=?", (symbol, interval)).fetchone()[0] or 0
        db.executemany("""INSERT INTO market_days VALUES(?,?,?,?,?)
            ON CONFLICT(symbol,interval,day) DO UPDATE SET source=excluded.source,bars=excluded.bars
            WHERE excluded.bars IS NOT NULL AND (bars IS NOT excluded.bars OR source!=excluded.source)""",
                       ((symbol, interval, day, source, bars) for day, bars in days.items()))
        if db.total_changes:
            _reindex(db, symbol, interval)
        db.execute("""INSERT INTO collection_state(symbol,interval,name) VALUES(?,?,?)
            ON CONFLICT(symbol,interval) DO UPDATE SET name=excluded.name WHERE excluded.name!=''""",
                   (symbol, interval, name))
        after = db.execute("SELECT sum(days) FROM market_runs WHERE symbol=? AND interval=?", (symbol, interval)).fetchone()[0]
        return (after - before) * (48 if interval == "5m" else 1)


def request(symbol, interval):
    with connection() as db:
        db.execute("""INSERT INTO collection_state(symbol,interval,requested) VALUES(?,?,?)
            ON CONFLICT(symbol,interval) DO UPDATE SET requested=excluded.requested WHERE requested IS NULL""",
                   (symbol, interval, time.time()))


def pending(interval, limit):
    if not path().is_file():
        return []
    with connection() as db:
        return [row[0] for row in db.execute("""SELECT symbol FROM collection_state WHERE interval=?
            AND requested IS NOT NULL ORDER BY requested LIMIT ?""", (interval, limit))]


def progress(symbol, interval):
    if not path().is_file():
        return {}
    with connection() as db:
        row = db.execute("SELECT * FROM collection_state WHERE symbol=? AND interval=?", (symbol, interval)).fetchone()
        return dict(row) if row else {}


def checkpoint(symbol, interval, *, target=None, next_end=None, error=None, done=False):
    with connection() as db:
        db.execute("""INSERT INTO collection_state(symbol,interval,updated,target,next_end,error)
            VALUES(?,?,?,?,?,?) ON CONFLICT(symbol,interval) DO UPDATE SET
            updated=excluded.updated,target=excluded.target,next_end=excluded.next_end,error=excluded.error,
            requested=CASE WHEN ? THEN NULL ELSE requested END""",
                   (symbol, interval, time.time(), target, next_end, error, done))


def attempted():
    if not path().is_file():
        return {}
    with connection() as db:
        return dict(db.execute("SELECT symbol,max(updated) FROM collection_state GROUP BY symbol"))


def stats(symbol=None):
    result = []
    for interval, (warmup, lengths) in INTERVALS.items():
        item = dict(interval=interval, symbols=0, bars=0, start_date=None, end_date=None,
                    samples={str(day): 0 for day in lengths}, failed=0, pending=0)
        result.append(item)
        if not path().is_file():
            continue
        where = " WHERE interval=?" + (" AND symbol=?" if symbol else "")
        args = (interval, symbol) if symbol else (interval,)
        with connection() as db:
            db.execute("BEGIN")
            for run in db.execute("SELECT first_day,last_day,days FROM market_runs" + where, args):
                item["start_date"] = min(item["start_date"] or run[0], run[0])
                item["end_date"] = max(item["end_date"] or run[1], run[1])
                item["bars"] += run[2] * (48 if interval == "5m" else 1)
                for length in lengths:
                    item["samples"][str(length)] += max(0, run[2] - warmup - length + 1)
            item["symbols"] = db.execute("SELECT count(distinct symbol) FROM market_runs" + where, args).fetchone()[0]
            item["failed"], item["pending"] = db.execute(
                "SELECT count(error),count(requested) FROM collection_state" + where, args).fetchone()
    return result


def draw(interval, days, symbol, start_date):
    """Draw a stock uniformly, then one of its eligible windows uniformly."""
    warmup, lengths = INTERVALS[interval]
    if type(days) is not int or days not in lengths:
        raise ValueError("不支持该训练时长")
    count = warmup + days
    unavailable = "暂无符合条件的历史行情，请补采或更换标的、起点或训练时长"
    if not path().is_file():
        raise ValueError(unavailable)
    sql = """SELECT r.*,s.name FROM market_runs r JOIN collection_state s USING(symbol,interval)
        WHERE interval=? AND days>=?"""
    params = [interval, count]
    if symbol:
        sql += " AND symbol=?"
        params.append(symbol)
    if start_date:
        sql += " AND first_day<=? AND last_day>=?"
        params.extend((start_date, start_date))
    with connection() as db:
        db.execute("BEGIN")
        runs = db.execute(sql, params).fetchall()
        if start_date:
            # Explicit dates are exact. A weekend, a suspension or a known gap
            # cannot accidentally become a different trading exercise.
            random.shuffle(runs)
        elif runs:
            selected = random.choice(sorted({r["symbol"] for r in runs}))
            eligible = [r for r in runs if r["symbol"] == selected]
            runs = random.choices(eligible, weights=[r["days"] - count + 1 for r in eligible])
        for run in runs:
            args = (run["symbol"], interval, run["first_day"], run["last_day"])
            query = " FROM market_days WHERE symbol=? AND interval=? AND day BETWEEN ? AND ?"
            if start_date:
                offset = db.execute("SELECT count(*)" + query + " AND day<?", (*args, start_date)).fetchone()[0] - warmup
                if offset < 0 or offset + count > run["days"]:
                    continue
            else:
                offset = random.randrange(run["days"] - count + 1)
            rows = db.execute("SELECT day,source,bars" + query + " ORDER BY day LIMIT ? OFFSET ?",
                              (*args, count, offset)).fetchall()
            if len(rows) != count or (start_date and rows[warmup]["day"] != start_date):
                continue
            candles = []
            for day, _, data in rows:
                stamp = market_timestamp(datetime.fromisoformat(day))
                previous = candles[-1]["c"] if candles else None
                for minutes, bar in zip(_MINUTES if interval == "5m" else (0,), json.loads(zlib.decompress(data)), strict=True):
                    if previous is not None:
                        bar.setdefault("pre_close", previous)
                    candles.append({**bar, "t": stamp + minutes * 60, "date": day})
            return {"symbol": run["symbol"], "name": run["name"] or run["symbol"],
                    "source": "、".join(dict.fromkeys(row["source"] for row in rows)), "candles": candles}
    raise ValueError(unavailable)
