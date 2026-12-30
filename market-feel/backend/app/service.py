from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, time
from typing import Callable
from zoneinfo import ZoneInfo

from app.domain import DistributionResponse, MarketFeelSnapshot, Verdict, make_snapshot
from app.source import CompositeSource, MarketFrame, SourceError
from app.store import SnapshotStore


SHANGHAI = ZoneInfo("Asia/Shanghai")


def market_state(now: datetime) -> str:
    local = now.astimezone(SHANGHAI)
    if local.weekday() >= 5:
        return "closed"
    current = local.time().replace(tzinfo=None)
    if current < time(9, 30):
        return "preopen"
    if current <= time(11, 30):
        return "trading"
    if current < time(13, 0):
        return "lunch"
    if current <= time(15, 0):
        return "trading"
    return "closed"


def should_collect(now: datetime, has_final_today: bool = False) -> bool:
    local = now.astimezone(SHANGHAI)
    if local.weekday() >= 5 or has_final_today:
        return False
    current = local.time().replace(tzinfo=None)
    return time(9, 31) <= current <= time(11, 31) or time(13, 0) <= current <= time(15, 15)


def frame_is_stale(frame: MarketFrame, now: datetime, state: str) -> bool:
    local_now = now.astimezone(SHANGHAI)
    source_time = frame.source_time.astimezone(SHANGHAI)
    if source_time.date() != local_now.date():
        return True
    if state == "trading":
        return (local_now - source_time).total_seconds() > 120
    if state == "lunch":
        return source_time.time() < time(11, 29)
    if state == "closed" and local_now.time() >= time(15, 5):
        return source_time.time() < time(14, 59)
    return state == "preopen"


class MarketFeelService:
    def __init__(
        self,
        store: SnapshotStore,
        *,
        source: object | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.source = source or CompositeSource()
        self.clock = clock or (lambda: datetime.now(SHANGHAI))
        self._collect_lock = asyncio.Lock()
        self._last_signature: str | None = None
        self._stable_close_pulls = 0

    async def collect(self) -> MarketFeelSnapshot:
        async with self._collect_lock:
            now = self.clock().astimezone(SHANGHAI)
            frame = await self.source.fetch()
            state = market_state(now)
            distribution_signature = hashlib.sha256(
                (f"{frame.benchmark_pct:.4f}|" + ",".join(f"{value:.2f}" for value in frame.returns_pct)).encode()
            ).hexdigest()
            closing_window = state == "closed" and time(15, 5) <= now.time().replace(tzinfo=None) <= time(15, 15)
            if closing_window and distribution_signature == self._last_signature:
                self._stable_close_pulls += 1
            elif closing_window:
                self._stable_close_pulls = 1
            else:
                self._stable_close_pulls = 0
            self._last_signature = distribution_signature
            final = closing_window and self._stable_close_pulls >= 2
            stale = frame_is_stale(frame, now, state)
            snapshot, distribution = make_snapshot(
                snapshot_id=now.strftime("%Y%m%d-%H%M"),
                trade_date=frame.trade_date,
                as_of=now.replace(second=0, microsecond=0),
                market_state=state,
                final=final,
                benchmark_pct=frame.benchmark_pct,
                returns_pct=frame.returns_pct,
                expected_count=frame.expected_count,
                source=frame.source,
                source_time=frame.source_time,
                received_at=now,
                stale=stale,
                warnings=frame.warnings,
                publication_block_reason=(
                    "09:35 前全市场样本仍在形成，暂不合成或分享结论。"
                    if state == "trading" and now.time().replace(tzinfo=None) < time(9, 35)
                    else None
                ),
            )
            return self.store.save(snapshot, distribution)

    def latest(self) -> MarketFeelSnapshot | None:
        snapshot = self.store.latest()
        if snapshot is not None:
            now = self.clock().astimezone(SHANGHAI)
            state = market_state(now)
            source_time = snapshot.data_quality.source_time.astimezone(SHANGHAI)
            same_trade_date = snapshot.trade_date == now.strftime("%Y-%m-%d")
            stale_latest = False
            stale_reason = "行情尚未刷新，暂不可分享。"
            if state == "trading":
                stale_latest = not same_trade_date or (
                    not snapshot.final and (now - source_time).total_seconds() > 120
                )
            elif state == "lunch":
                # The 11:30 snapshot is intentionally held through the midday break.
                stale_latest = not same_trade_date or (
                    not snapshot.final and source_time.time() < time(11, 29)
                )
            elif state == "closed" and not snapshot.final:
                stale_latest = True
                stale_reason = "收盘数据待核实，暂不可分享。"
            elif state == "preopen" and not snapshot.final:
                stale_latest = True
                stale_reason = "上一交易日尚无收盘定稿，暂不可分享。"
            if stale_latest:
                quality = snapshot.data_quality.model_copy(update={"stale": True, "share_allowed": False})
                return snapshot.model_copy(
                    update={
                        "data_quality": quality,
                        "verdict": Verdict(
                            code="data_pending",
                            reason=stale_reason,
                        ),
                    }
                )
            return snapshot
        return None

    def get(self, snapshot_id: str) -> MarketFeelSnapshot | None:
        return self.store.get(snapshot_id)

    def distribution(self, snapshot_id: str) -> DistributionResponse | None:
        return self.store.distribution(snapshot_id)

    def history(self, limit: int = 30) -> list[MarketFeelSnapshot]:
        return self.store.history(limit)

    async def scheduler(self) -> None:
        while True:
            now = self.clock().astimezone(SHANGHAI)
            latest = self.store.latest()
            has_final = bool(latest and latest.trade_date == now.strftime("%Y-%m-%d") and latest.final)
            if should_collect(now, has_final_today=has_final):
                try:
                    await self.collect()
                except (SourceError, OSError, ValueError):
                    pass
            delay = max(1.0, 60.0 - datetime.now(SHANGHAI).second)
            await asyncio.sleep(delay)
