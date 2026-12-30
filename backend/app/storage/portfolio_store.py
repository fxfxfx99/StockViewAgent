"""Personal execution journal, kept separate from the shared market archives."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import settings
from app.schemas.tracking import canonical_symbol, today
from app.storage import sqlite_bootstrap

_SCHEMA = """
CREATE TABLE trades(
 seq INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, id TEXT NOT NULL, symbol TEXT NOT NULL,
 traded_on TEXT NOT NULL, side TEXT NOT NULL, shares INTEGER NOT NULL,
 price TEXT NOT NULL, fee TEXT NOT NULL, reason TEXT NOT NULL,
 voided INTEGER NOT NULL DEFAULT 0, UNIQUE(user_id, id));
CREATE INDEX trade_user_day ON trades(user_id, traded_on, seq);
"""


class Trade(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: UUID
    symbol: str
    traded_on: date
    side: Literal["buy", "sell"]
    shares: int = Field(gt=0, le=1_000_000_000, strict=True)
    price: Decimal = Field(gt=0, max_digits=11, decimal_places=4)
    fee: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=2)
    reason: str = Field(min_length=1, max_length=1000)
    _symbol = field_validator("symbol")(canonical_symbol)

    @field_validator("traded_on")
    @classmethod
    def check_day(cls, value):
        if value > today():
            raise ValueError("交易日期不能晚于今天")
        return value


def _connection():
    return sqlite_bootstrap.connection(settings.data_dir / "portfolio.sqlite3", _SCHEMA)


def _rows(db, uid):
    return [dict(row) for row in db.execute(
        "SELECT id,symbol,traded_on,side,shares,price,fee,reason FROM trades "
        "WHERE user_id=? AND voided=0 ORDER BY traded_on,seq", (uid,))]


def replay(rows):
    positions = defaultdict(lambda: {"shares": 0, "cost": Decimal(0), "realized": Decimal(0)})
    for row in rows:
        p = positions[row["symbol"]]
        shares, price, fee = row["shares"], Decimal(row["price"]), Decimal(row["fee"])
        row["realized"] = None
        if row["side"] == "buy":
            p["shares"] += shares
            p["cost"] += price * shares + fee
        else:
            if shares > p["shares"]:
                raise ValueError(f"{row['traded_on']} {row['symbol']} 卖出数量超过当时持股，请先核对交易顺序")
            basis = p["cost"] if shares == p["shares"] else p["cost"] * shares / p["shares"]
            gain = shares * price - fee - basis
            p["cost"] -= basis
            p["shares"] -= shares
            p["realized"] += gain
            row["realized"] = float(round(gain, 2))
    return positions


def journal(uid):
    with _connection() as db:
        rows = _rows(db, uid)
    return replay(rows), list(reversed(rows))


def record(uid, trade):
    item = trade.model_dump(mode="json")
    with _connection() as db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT * FROM trades WHERE user_id=? AND id=?", (uid, item["id"])).fetchone()
        if prior:
            if prior["voided"] or any(prior[key] != value for key, value in item.items()):
                raise ValueError("交易编号已使用，请刷新后核对")
            return item
        db.execute("""INSERT INTO trades(user_id,id,symbol,traded_on,side,shares,price,fee,reason)
                      VALUES(:user_id,:id,:symbol,:traded_on,:side,:shares,:price,:fee,:reason)""",
                   {**item, "user_id": uid})
        replay(_rows(db, uid))  # Also protect later sales on backdated changes.
    return item


def void(uid, identifier):
    with _connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("UPDATE trades SET voided=1 WHERE user_id=? AND id=? AND voided=0",
                          (uid, str(identifier))).rowcount:
            raise LookupError
        replay(_rows(db, uid))
