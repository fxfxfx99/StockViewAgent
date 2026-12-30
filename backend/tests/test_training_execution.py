"""No network or historical datasets. All execution bars are local fixtures."""
from copy import deepcopy
from datetime import datetime
import json
from zoneinfo import ZoneInfo

import pytest

from app.services.quant_backtest import run_target_backtest
from app.services.training_execution import advance, initial_account


SYMBOL = "600001.SS"
CASH = 100_000


def candle(day, hour=10, minute=0, *, opening=10, close=10, volume=1_000_000, **fields):
    t = int(datetime(2025, 3, day, hour, minute, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp())
    return dict(t=t, o=opening, h=max(opening, close), l=min(opening, close), c=close, v=volume, **fields)


def step(previous, bar, target, prior=None, *, interval="5m", t_plus_one=True, symbol=SYMBOL, cash=CASH):
    state = json.loads(json.dumps(prior["state"], allow_nan=False)) if prior else None
    original = deepcopy((state, previous, bar))
    result = advance(symbol=symbol, interval=interval, t_plus_one=t_plus_one, initial_cash=cash,
                     state=state, previous=previous, bar=bar, target=target)
    assert original == (state, previous, bar)
    public = {key: value for key, value in result.items() if key != "state"}
    assert set(public) == {"trade", "account", "message"}
    assert public["message"]
    assert set(public["account"]) == set(initial_account(cash))
    if public["trade"]:
        assert set(public["trade"]) == {"side", "price", "shares", "fee", "partial"}
    encoded = json.dumps(public, allow_nan=False)
    assert symbol not in encoded and str(bar["t"]) not in encoded and "2025-03-" not in encoded
    return result


def test_empty_accounts_and_daily_replay_match_shared_engine():
    initial = initial_account(CASH)
    assert initial["cash"] == initial["equity"] == initial["benchmark_equity"] == CASH
    assert not any(value for name, value in initial.items() if name not in {"cash", "equity", "benchmark_equity"})
    bars = [candle(3), candle(4, opening=10.2, close=10.5), candle(5, close=10.1), candle(6, opening=10.2)]
    buy = step(*bars[:2], 0.5, interval="1d")
    hold = step(*bars[1:3], None, buy, interval="1d")
    sell = step(*bars[2:], 0, hold, interval="1d")
    assert buy["trade"]["price"] > bars[1]["o"]
    assert buy["account"]["available"] == 0
    assert hold["trade"] is None and hold["account"]["available"] == buy["account"]["shares"]
    assert sell["account"]["shares"] == sell["account"]["avg_cost"] == sell["account"]["weight"] == 0
    assert sell["trade"]["side"] == "sell"
    engine = run_target_backtest(
        bars_by_symbol={SYMBOL: bars}, targets_by_t={bars[0]["t"]: {SYMBOL: 0.5}, bars[2]["t"]: {SYMBOL: 0}},
        initial_cash=CASH, evaluation_start=bars[1]["t"],
    )
    assert sell["account"]["equity"] == pytest.approx(engine["final_state"]["cash"])
    for key in ("total_fees", "trade_count", "max_drawdown_pct"):
        assert sell["account"][key] == engine["performance"][key]
    assert sell["account"]["return_pct"] == engine["performance"]["total_return_pct"]


@pytest.mark.parametrize("interval", ["1d", "5m"])
def test_benchmark_waits_for_tradable_open_then_holds_first_fill(interval):
    bars = [candle(3), candle(4, opening=11, close=11, volume=2_000), candle(5), candle(6, close=10.5)]
    blocked = step(*bars[:2], 1, interval=interval)
    assert "涨停" in blocked["message"] and blocked["trade"] is None
    assert blocked["account"] == initial_account(CASH)
    filled = step(*bars[1:3], 1, blocked, interval=interval)
    assert filled["trade"]["partial"] and filled["trade"]["shares"] == 200
    assert filled["account"]["excess_pct"] == 0
    held = step(*bars[2:], None, filled, interval=interval)
    assert held["account"]["benchmark_equity"] == pytest.approx(filled["account"]["equity"] + 100)
    assert held["account"]["excess_pct"] == 0 and held["account"]["trade_count"] == 1


def test_same_day_t1_cannot_sell_even_after_lunch_and_rollover_unlocks_only_old_shares():
    a, b, c, d, e = candle(3), candle(3, 11, 30), candle(3, 13, 5), candle(4, 9, 35), candle(4, 9, 40)
    buy = step(a, b, 0.25)
    assert buy["account"]["available"] == 0
    blocked = step(b, c, 0, buy)
    assert blocked["trade"] is None and "T+1" in blocked["message"]
    added = step(c, d, 1, blocked)
    assert added["account"]["available"] == buy["account"]["shares"]
    sold = step(d, e, 0, added)
    assert sold["trade"]["partial"] and sold["trade"]["shares"] == buy["account"]["shares"]
    assert sold["account"]["shares"] == added["trade"]["shares"] and sold["account"]["available"] == 0
    assert sold["account"]["avg_cost"] == added["account"]["avg_cost"]


def test_intraday_t0_full_round_trip_costs_drawdown_and_cash_budget():
    a, b, c = [candle(3, 10, minute, opening=20, close=20) for minute in (0, 5, 10)]
    buy = step(a, b, 1, t_plus_one=False)
    account = buy["account"]
    assert account["shares"] == account["available"] == 4900
    assert 0 <= account["cash"] < 100 * b["o"]
    assert account["avg_cost"] > buy["trade"]["price"] > b["o"]
    sold = step(b, c, 0, buy, t_plus_one=False)
    assert sold["trade"]["side"] == "sell" and sold["trade"]["price"] <= c["o"]
    final = sold["account"]
    assert final["shares"] == final["available"] == final["avg_cost"] == 0
    assert final["total_fees"] == pytest.approx(buy["trade"]["fee"] + sold["trade"]["fee"])
    assert final["trade_count"] == 2 and final["return_pct"] < 0
    assert final["max_drawdown_pct"] == -final["return_pct"]
    assert final["cash"] == final["equity"] < CASH


def test_intraday_limits_follow_last_session_close_not_previous_minute():
    a = candle(3, 15)
    b = candle(4, 9, 35, opening=10.5, close=10.8)
    c = candle(4, 9, 40, opening=11, close=10.5)
    d = candle(4, 9, 45, opening=9, close=9.1)
    buy = step(a, b, 0.25, t_plus_one=False)
    blocked_buy = step(b, c, 1, buy, t_plus_one=False)
    assert "涨停" in blocked_buy["message"] and blocked_buy["trade"] is None
    blocked_sell = step(c, d, 0, blocked_buy, t_plus_one=False)
    assert "跌停" in blocked_sell["message"] and blocked_sell["trade"] is None
    # Explicit ex-right reference takes precedence over last session's close.
    overridden = step(a, {**b, "pre_close": 9.5}, 1)
    assert "涨停" in overridden["message"] and overridden["trade"] is None


@pytest.mark.parametrize("fields", [{"suspended": True}, {"tradable": False}, {"volume": 0}])
def test_untradable_open_never_fills_either_account(fields):
    result = step(candle(3), candle(3, 10, 5, **fields), 1)
    assert result["trade"] is None and result["account"] == initial_account(CASH)
    assert "停牌" in result["message"]


def test_intraday_capacity_uses_only_preceding_volume_and_benchmark_waits_for_first_fill():
    a, b = candle(3, volume=10), candle(3, 10, 5, volume=3_000)
    rejected = step(a, b, 1)
    assert rejected["trade"] is None and rejected["account"]["benchmark_equity"] == CASH
    c = candle(3, 10, 10, volume=1, close=9.5)
    first = step(b, c, 1, rejected)
    alternative = step(b, {**c, "v": 100_000, "c": 10.5, "h": 10.5}, 1, rejected)
    assert first["trade"] == alternative["trade"]
    assert first["trade"]["partial"] and first["trade"]["shares"] == 300
    assert first["account"]["benchmark_equity"] == first["account"]["equity"]
    assert first["account"]["equity"] < alternative["account"]["equity"]


def test_board_lot_fee_budget_and_invalid_progress():
    a, b = candle(3), candle(3, 10, 5)
    assert step(a, b, 1, cash=1_005)["trade"] is None
    assert step(a, b, 1, cash=1_500, symbol="688001.SS")["trade"] is None
    assert step(a, b, 1, cash=1_500)["trade"]["shares"] == 100
    with pytest.raises(ValueError, match="目标仓位"):
        step(a, b, 0.3)
    with pytest.raises(ValueError, match="时间点"):
        step(a, b, None, step(a, b, 1))
    with pytest.raises(ValueError, match="复权"):
        step(a, {**b, "price_basis": "qfq"}, 0.25)


@pytest.mark.parametrize("t_plus_one", [True, False])
def test_five_minute_sessions_reconcile_all_240_decisions_after_json_restore(t_plus_one):
    previous = candle(7, 15)
    prior = None
    cash, shares, available = CASH, 0, 0
    peak, drawdown = CASH, 0
    for index in range(240):
        day, slot = divmod(index, 48)
        if slot == 0:
            available = shares
        minutes = 9 * 60 + 35 + 5 * slot + (90 if slot >= 24 else 0)
        bar = candle(10 + day, *divmod(minutes, 60), opening=previous["c"],
                     close=10 + (index % 9 - 4) / 100, volume=(50_000, 500, 0, 1_000_000)[index % 4])
        target = (1, 0.5, None, 0, 0.75, 0.25, 0)[index % 7]
        prior = step(previous, bar, target, prior, t_plus_one=t_plus_one)
        account, fill = prior["account"], prior["trade"]
        if fill:
            delta = fill["shares"] if fill["side"] == "buy" else -fill["shares"]
            shares += delta
            cash -= delta * fill["price"] + fill["fee"]
            if not t_plus_one or delta < 0:
                available += delta
        equity = cash + shares * bar["c"]
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak * 100)
        assert 0 <= available == account["available"] <= shares == account["shares"]
        assert account["cash"] == pytest.approx(cash, abs=0.0001)
        assert account["equity"] == pytest.approx(equity, abs=0.0001)
        assert account["max_drawdown_pct"] == round(drawdown, 4)
        previous = bar
