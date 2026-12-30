"""One historical training decision, executed at the next bar's open.

Only the two adjacent bars are inputs. Persist the returned state privately.
The public projections deliberately omit market identity and timestamps.
"""
from __future__ import annotations

from copy import deepcopy
import math

from app.services import quant_backtest, trading_rules


_REJECTIONS = {
    "not_tradable": "停牌或当前无成交，委托未成交",
    "limit_up": "触及涨停价，买入未成交",
    "limit_down": "触及跌停价，卖出未成交",
    "t_plus_one": "T+1 模式下，当日买入的股票下一交易日才可卖出",
    "volume_capacity_unavailable": "上一根成交量不足，委托未成交",
    "insufficient_cash_or_order_size": "资金或可成交数量不足最低买入要求",
    "insufficient_cash_for_fees": "可用资金不足以支付卖出费用",
    "order_size_or_capacity": "可卖数量或成交容量不足最低卖出要求",
    "unmodeled_corporate_action": "除权除息资料不完整，委托未成交",
    "adjusted_price_without_raw_execution_price": "缺少不复权开盘价，委托未成交",
    "invalid_open": "缺少有效开盘价，委托未成交",
}


def _check_cash(initial_cash):
    if isinstance(initial_cash, bool) or not math.isfinite(initial_cash) or initial_cash <= 0:
        raise ValueError("初始资金须为正数")


def initial_account(initial_cash: float) -> dict:
    _check_cash(initial_cash)
    return {
        "cash": initial_cash, "shares": 0, "available": 0, "avg_cost": 0.0,
        "weight": 0.0, "equity": initial_cash, "return_pct": 0.0,
        "benchmark_equity": initial_cash, "benchmark_return_pct": 0.0,
        "excess_pct": 0.0, "max_drawdown_pct": 0.0, "total_fees": 0.0, "trade_count": 0,
    }


def _overnight(symbol, previous, bar, target, engine, initial_cash, t_plus_one):
    # The same overnight transition applies at a minute session's first open.
    # The preceding row is context for liquidity and limits, never a second fill.
    result = quant_backtest.run_target_backtest(
        bars_by_symbol={symbol: [previous, bar]},
        targets_by_t={} if target is None else {previous["t"]: {symbol: target}},
        evaluation_start=bar["t"], evaluation_end=bar["t"],
        initial_state=engine, initial_cash=initial_cash, t_plus_one=t_plus_one,
    )
    trade = None
    if result["trades"]:
        fill = result["trades"][0]
        trade = {"side": fill["side"], "price": fill["price"], "shares": fill["volume"],
                 "fee": fill["fee"]["total"], "partial": fill["partial"]}
    rejected = result["rejected_orders"]
    return result["final_state"], trade, rejected[0]["reason"] if rejected else None


def _affordable(symbol, price, cash, quantity, cost, day):
    """Reserve the full fee, including minimum commission, before buying."""
    low, high = 0, quantity
    while low < high:
        mid = (low + high + 1) // 2
        fee = trading_rules.fees(symbol, price, mid, "buy", cost, day)["total"]
        if price * mid + fee <= cash + 1e-8:
            low = mid
        else:
            high = mid - 1
    return low


def _intraday(symbol, previous, bar, target, engine, initial_cash, t_plus_one):
    """Within a trading day, preserve the overnight sellable balance."""
    day = trading_rules.trade_date(bar["t"])
    ledger = deepcopy(engine) if engine else {
        "cash": initial_cash, "positions": {symbol: 0}, "available": {symbol: 0},
        "cost_basis": {symbol: 0.0}, "last_prices": {}, "last_trade_date": day,
    }
    ledger["last_prices"][symbol] = bar["c"]
    if target is None:
        return ledger, None, None

    held, available = ledger["positions"][symbol], ledger["available"][symbol]
    cash, opening = ledger["cash"], bar["o"]
    step = 1 if trading_rules.board_for(symbol, bar) in {"star", "beijing"} else 100
    desired = int((cash + held * opening) * target / opening) // step * step
    if desired == held:
        return ledger, None, None
    side = "buy" if desired > held else "sell"
    requested = abs(desired - held)
    cost = quant_backtest._default_cost_model()
    price = quant_backtest._slip_price(opening, side, cost)
    # Never infer a daily limit from the preceding minute's close.
    reason = trading_rules.execution_block_reason(symbol, bar, None, side, price, day)
    if symbol in ledger.get("unresolved_corporate_actions", []):
        reason = "unmodeled_corporate_action"
    if reason:
        return ledger, None, reason
    if side == "sell" and t_plus_one and not available:
        return ledger, None, "t_plus_one"

    # At the open, this bar's eventual volume is unknown. Use the same
    # participation cap as daily execution on the last disclosed bar.
    capacity = int(previous["v"] * cost["max_volume_participation"])
    if capacity <= 0:
        return ledger, None, "volume_capacity_unavailable"
    quantity = min(requested, capacity)
    if side == "buy":
        quantity = _affordable(symbol, price, cash, quantity, cost, day)
    else:
        quantity = min(quantity, available if t_plus_one else held)
    quantity = trading_rules.order_quantity(symbol, quantity, side=side, held=held, bar=bar)
    if not quantity:
        reason = "insufficient_cash_or_order_size" if side == "buy" else "order_size_or_capacity"
        return ledger, None, reason

    fee = trading_rules.fees(symbol, price, quantity, side, cost, day)["total"]
    gross = price * quantity
    if side == "buy":
        ledger["cash"] = max(0.0, cash - gross - fee)
        ledger["cost_basis"][symbol] += gross + fee
        ledger["positions"][symbol] += quantity
        if not t_plus_one:
            ledger["available"][symbol] += quantity
    else:
        if cash + gross < fee:
            return ledger, None, "insufficient_cash_for_fees"
        ledger["cash"] = cash + gross - fee
        ledger["cost_basis"][symbol] *= (held - quantity) / held
        ledger["positions"][symbol] -= quantity
        ledger["available"][symbol] -= quantity
    return ledger, {"side": side, "price": price, "shares": quantity,
                    "fee": fee, "partial": quantity < requested}, None


def _message(target, trade, reason, shares):
    if trade:
        action = "买入" if trade["side"] == "buy" else "卖出"
        status = "部分成交，" if trade["partial"] else "已成交，"
        return f"{status}以 {trade['price']:.2f} 元{action} {trade['shares']} 股"
    if reason:
        return _REJECTIONS.get(reason, "本次委托未成交")
    if target is None:
        return "保持仓位，未提交委托"
    if target and not shares:
        return _REJECTIONS["insufficient_cash_or_order_size"]
    return "当前持仓已符合目标，无需调仓"


def advance(*, symbol: str, interval: str, t_plus_one: bool, initial_cash: float,
            state: dict | None, previous: dict, bar: dict, target: float | None) -> dict:
    """Settle one decision and revalue both accounts at the newly revealed close."""
    _check_cash(initial_cash)
    symbol = symbol.upper()
    if isinstance(target, bool) or target not in (None, 0, 0.25, 0.5, 0.75, 1):
        raise ValueError("请选择有效的目标仓位")
    before = state or {}
    if previous["t"] >= bar["t"] or before.get("last_t", previous["t"]) != previous["t"]:
        raise ValueError("训练时间点不连续")
    day = trading_rules.trade_date(bar["t"])
    overnight = day != trading_rules.trade_date(previous["t"])
    if interval == "1d" and not overnight:
        raise ValueError("日线交易日重复")
    if day < "2015-08-01":
        raise ValueError("该时段缺少历史交易费率")
    for row in (previous, bar):
        if (any(trading_rules.finite(row.get(k)) <= 0 for k in ("o", "c"))
                or trading_rules.finite(row.get("v"), -1) < 0
                or row.get("price_basis", "raw") != "raw" or row.get("volume_unit", "shares") != "shares"):
            raise ValueError("模拟撮合需要有效的不复权行情和股数成交量")
    previous = {"price_basis": "raw", "volume_unit": "shares", **previous}
    bar = {"price_basis": "raw", "volume_unit": "shares", **bar}
    if bar["v"] == 0:
        bar["tradable"] = False
    reference = trading_rules.finite(bar.get("pre_close"))
    if reference <= 0:
        reference = previous["c"] if overnight else before.get("pre_close") or previous.get("pre_close")
    if reference and not overnight:
        # Across dates, leave an absent reference for the daily engine to
        # infer after applying any known overnight corporate actions.
        bar["pre_close"] = reference

    execute = _overnight if overnight else _intraday
    player, trade, reason = execute(symbol, previous, bar, target, before.get("player"), initial_cash, t_plus_one)
    # Retry a rejected benchmark entry. Once any shares fill, buy-and-hold
    # never rebalances, even after a capacity-limited partial fill.
    entered = before.get("benchmark_entered", False)
    benchmark, entry, _ = execute(symbol, previous, bar, None if entered else 1,
                                  before.get("benchmark"), initial_cash, t_plus_one)
    shares = player["positions"][symbol]
    market_value = shares * bar["c"]
    equity = player["cash"] + market_value
    benchmark_equity = benchmark["cash"] + benchmark["positions"][symbol] * bar["c"]
    peak = max(before.get("peak", initial_cash), equity)
    drawdown = max(before.get("max_drawdown_pct", 0.0), 100 * (peak - equity) / peak)
    total_fees = round(before.get("total_fees", 0.0) + (trade["fee"] if trade else 0.0), 4)
    trade_count = before.get("trade_count", 0) + int(trade is not None)
    after = {
        "player": player, "benchmark": benchmark, "benchmark_entered": entered or entry is not None,
        "last_t": bar["t"], "pre_close": reference, "peak": peak, "max_drawdown_pct": drawdown,
        "total_fees": total_fees, "trade_count": trade_count,
    }
    account = {
        "cash": round(player["cash"], 4), "shares": shares, "available": player["available"][symbol],
        "avg_cost": round(player["cost_basis"][symbol] / shares, 6) if shares else 0.0,
        "weight": round(market_value / equity, 8) if equity else 0.0, "equity": round(equity, 4),
        "return_pct": round(100 * (equity / initial_cash - 1), 4),
        "benchmark_equity": round(benchmark_equity, 4),
        "benchmark_return_pct": round(100 * (benchmark_equity / initial_cash - 1), 4),
        "excess_pct": round(100 * (equity - benchmark_equity) / initial_cash, 4),
        "max_drawdown_pct": round(drawdown, 4), "total_fees": total_fees, "trade_count": trade_count,
    }
    return {"state": after, "account": account, "trade": trade,
            "message": _message(target, trade, reason, shares)}
