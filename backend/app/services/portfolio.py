"""Read-only, long-only exposure diagnostics. No implied trades or cash balance."""
from collections import defaultdict
from decimal import Decimal
import re
import sqlite3

import numpy as np

from app.services.local_prices import local_daily
from app.storage import company_fundamentals_store, portfolio_store, watchlist_store


def _profiles(symbols):
    path = company_fundamentals_store.db_path()
    if not path.is_file() or not symbols:
        return {}
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            profiles = {}
            for symbol in symbols:
                row = db.execute("SELECT short_name,industry_name_c FROM company_basic_records "
                                 "WHERE symbol=? ORDER BY report_date DESC LIMIT 1", (symbol[:6],)).fetchone()
                if row:
                    profiles[symbol] = row
            return profiles
    except sqlite3.Error:
        return {}


def risk(series, weights):
    if not weights or any(item["as_of"] is None for item in series.values()):
        return {"reason": "部分标的缺少本地日线，暂不能计算整体风险。"}
    if len(series) > 100:
        return {"reason": "组合超过 100 只，暂只展示集中度。"}
    if any(item["adjustment"] == "raw" for item in series.values()):
        return {"reason": "部分股票只有未复权行情，除权除息可能扭曲结果，暂不计算波动与相关性。"}
    # Match both endpoints of each daily return. A suspension is not a zero return.
    moves = {}
    for symbol, item in series.items():
        days = item["days"]
        ordered = sorted(days)[-121:]
        moves[symbol] = {(a, b): days[b] / days[a] - 1 for a, b in zip(ordered, ordered[1:])}
    common = sorted(set.intersection(*(set(items) for items in moves.values())))
    if len(common) < 20:
        return {"reason": f"共有 {len(common)} 个可比日收益，至少需要 20 个。"}
    matrix = np.array([[moves[s][pair] for s in weights] for pair in common])
    w = np.array(list(weights.values()))
    returns = matrix @ w
    cov = np.atleast_2d(np.cov(matrix, rowvar=False))
    variance = max(float(w @ cov @ w), 0)
    contribution = w * (cov @ w) / variance if variance > 1e-18 else None
    symbols = list(weights)
    correlated = []
    for i, symbol in enumerate(symbols):
        for j in range(i):
            denom = float(cov[i, i] * cov[j, j]) ** 0.5
            if denom > 1e-18:
                correlated.append({"a": symbols[j], "b": symbol, "r": round(float(cov[i, j]) / denom, 3)})
    curve = np.cumprod(np.r_[1.0, 1 + returns])
    return {"start": common[0][0], "end": common[-1][1], "observations": len(common),
            "volatility_pct": round((variance * 252) ** 0.5 * 100, 2),
            "drawdown_pct": round(float(np.min(curve / np.maximum.accumulate(curve) - 1)) * 100, 2),
            "contributions": {s: round(float(c) * 100, 2) for s, c in zip(weights, contribution)}
            if contribution is not None else {},
            "pairs": sorted(correlated, key=lambda item: -item["r"])[:8]}


def overview(uid, mode):
    owned = mode == "holdings"
    ledger, trades = portfolio_store.journal(uid) if owned else ({}, [])
    if owned:
        symbols = [s for s, p in ledger.items() if p["shares"]]
    else:
        symbols = [s for s in watchlist_store.load_symbols(uid) if re.fullmatch(r"\d{6}\.(SS|SZ|BJ)", s)]
    profiles = _profiles(symbols)
    latest_trade = {}
    for item in trades:
        latest_trade.setdefault(item["symbol"], item["traded_on"])
    prices = {s: local_daily(s) for s in symbols}
    rows, values = [], {}
    for symbol in symbols:
        data = prices[symbol]
        day = data["as_of"]
        price = data["days"][day] if day else None
        name, industry = profiles.get(symbol, (None, None))
        row = {"symbol": symbol, "name": name, "industry": industry or "行业未知",
               "price": price, "as_of": day, "source": data["source"], "adjustment": data["adjustment"]}
        if owned:
            p = ledger[symbol]
            row.update(shares=p["shares"], avg_cost=float(round(p["cost"] / p["shares"], 4)))
            if price and day >= latest_trade[symbol] and data["adjustment"] not in {"hfq", "后复权"}:
                amount = Decimal(str(price)) * p["shares"]
                values[symbol] = float(amount)
                row.update(value=float(round(amount, 2)), pnl=float(round(amount - p["cost"], 2)))
        else:
            values[symbol] = 1.0
        rows.append(row)
    total = sum(values.values()) if len(values) == len(symbols) else None
    weights = {s: v / total for s, v in values.items()} if total else {}
    industries = defaultdict(float)
    for row in rows:
        if row["symbol"] in weights:
            w = weights[row["symbol"]]
            row["weight_pct"] = round(w * 100, 2)
            industries[row["industry"]] += w
    return {"mode": mode, "positions": rows, "trades": trades,
            "realized": float(round(sum((p["realized"] for p in ledger.values()), Decimal(0)), 2)),
            "value": round(total, 2) if owned and total is not None else None,
            "pnl": round(sum(row["pnl"] for row in rows), 2) if owned and total is not None else None,
            "industries": [{"name": k, "weight_pct": round(v * 100, 2)}
                           for k, v in sorted(industries.items(), key=lambda pair: -pair[1])],
            "risk": risk(prices, weights) if symbols else {}}
