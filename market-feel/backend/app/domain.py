from __future__ import annotations

import bisect
import math
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field


VerdictCode = Literal[
    "broad_rally",
    "broad_selloff",
    "index_up_breadth_down",
    "index_down_breadth_up",
    "flat",
    "mixed",
    "data_pending",
]
MarketState = Literal["preopen", "trading", "lunch", "closed"]


class Benchmark(BaseModel):
    code: str = "000985"
    name: str = "中证全指"
    pct: float


class HistogramBucket(BaseModel):
    key: str
    label: str
    lower_pct: float | None
    upper_pct: float | None
    count: int


class Breadth(BaseModel):
    expected_count: int
    valid_count: int
    coverage: float = Field(ge=0, le=1)
    up_count: int
    down_count: int
    flat_count: int
    up_ratio: float = Field(ge=0, le=1)
    median_pct: float
    p25_pct: float
    p75_pct: float
    histogram: list[HistogramBucket]


VERDICT_TITLES: dict[VerdictCode, str] = {
    "index_up_breadth_down": "指数上涨，个股中位数下跌",
    "index_down_breadth_up": "指数下跌，个股中位数上涨",
    "broad_rally": "个股普涨",
    "broad_selloff": "个股普跌",
    "flat": "指数与个股中位数接近平盘",
    "mixed": "结构分化",
    "data_pending": "数据待核实",
}


class Verdict(BaseModel):
    code: VerdictCode
    reason: str

    @computed_field
    @property
    def title(self) -> str:
        # Reuse the saved classification without rewriting archived snapshots.
        return VERDICT_TITLES[self.code]


class DataQuality(BaseModel):
    source: str
    source_time: datetime
    received_at: datetime
    stale: bool
    share_allowed: bool
    warnings: list[str] = Field(default_factory=list)


class MarketFeelSnapshot(BaseModel):
    snapshot_id: str
    trade_date: str
    as_of: datetime
    market_state: MarketState
    final: bool
    benchmark: Benchmark
    breadth: Breadth
    gap_pp: float
    verdict: Verdict
    data_quality: DataQuality


class DistributionResponse(BaseModel):
    snapshot_id: str
    sample_count: int
    return_bps: list[int]


_HISTOGRAM_BOUNDS = (-5.0, -3.0, -2.0, -1.0, -0.5, 0.0, 0.5, 1.0, 2.0, 3.0, 5.0)


def _clean_returns(values: list[float | int | None]) -> list[float]:
    out: list[float] = []
    for value in values:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out.append(number)
    out.sort()
    return out


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("至少需要一个有效涨跌幅")
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _histogram(sorted_values: list[float]) -> list[HistogramBucket]:
    edges: list[float | None] = [None, *_HISTOGRAM_BOUNDS, None]
    buckets: list[HistogramBucket] = []
    for idx in range(len(edges) - 1):
        lower, upper = edges[idx], edges[idx + 1]
        if lower is None:
            count = bisect.bisect_left(sorted_values, upper)
            label = f"<{upper:g}%"
        elif upper is None:
            count = len(sorted_values) - bisect.bisect_left(sorted_values, lower)
            label = f"≥{lower:g}%"
        else:
            count = bisect.bisect_left(sorted_values, upper) - bisect.bisect_left(sorted_values, lower)
            label = f"{lower:g}%–{upper:g}%"
        buckets.append(
            HistogramBucket(
                key=f"bucket_{idx}",
                label=label,
                lower_pct=lower,
                upper_pct=upper,
                count=count,
            )
        )
    return buckets


def compute_breadth(returns_pct: list[float | int | None], expected_count: int) -> tuple[Breadth, list[int]]:
    values = _clean_returns(returns_pct)
    if not values:
        raise ValueError("没有有效的全市场涨跌幅")
    expected = max(int(expected_count), len(values), 1)
    up = sum(1 for value in values if value > 0)
    down = sum(1 for value in values if value < 0)
    flat = len(values) - up - down
    breadth = Breadth(
        expected_count=expected,
        valid_count=len(values),
        coverage=round(len(values) / expected, 6),
        up_count=up,
        down_count=down,
        flat_count=flat,
        up_ratio=round(up / len(values), 6),
        median_pct=round(_percentile(values, 0.5), 4),
        p25_pct=round(_percentile(values, 0.25), 4),
        p75_pct=round(_percentile(values, 0.75), 4),
        histogram=_histogram(values),
    )
    return breadth, [round(value * 100) for value in values]


def classify_verdict(
    benchmark_pct: float,
    breadth: Breadth,
    *,
    stale: bool = False,
    minimum_coverage: float = 0.95,
) -> Verdict:
    if stale or breadth.coverage < minimum_coverage:
        detail = "行情时间已滞后" if stale else f"有效样本覆盖率仅 {breadth.coverage:.1%}"
        return Verdict(code="data_pending", reason=f"{detail}，暂不合成市场结论。")

    median = breadth.median_pct
    up_ratio = breadth.up_ratio
    gap = benchmark_pct - median
    if benchmark_pct > 0 and median < 0 and up_ratio < 0.5 and gap >= 0.30:
        return Verdict(
            code="index_up_breadth_down",
            reason=f"中证全指上涨 {benchmark_pct:.2f}%，全A中位数下跌 {abs(median):.2f}%，上涨个股占 {up_ratio:.0%}。",
        )
    if benchmark_pct < 0 and median > 0 and up_ratio > 0.5 and gap <= -0.30:
        return Verdict(
            code="index_down_breadth_up",
            reason=f"中证全指下跌 {abs(benchmark_pct):.2f}%，全A中位数上涨 {median:.2f}%，上涨个股占 {up_ratio:.0%}。",
        )
    if median >= 0.30 and up_ratio >= 0.60:
        return Verdict(
            code="broad_rally",
            reason=f"全A中位数上涨 {median:.2f}%，上涨个股占 {up_ratio:.0%}。",
        )
    if median <= -0.30 and up_ratio <= 0.40:
        return Verdict(
            code="broad_selloff",
            reason=f"全A中位数下跌 {abs(median):.2f}%，上涨个股仅占 {up_ratio:.0%}。",
        )
    if abs(benchmark_pct) < 0.20 and abs(median) < 0.20 and 0.45 <= up_ratio <= 0.55:
        return Verdict(
            code="flat",
            reason=f"指数与全A中位数都接近平盘，上涨个股占 {up_ratio:.0%}。",
        )
    return Verdict(
        code="mixed",
        reason=f"中证全指 {benchmark_pct:+.2f}%，全A中位数 {median:+.2f}%，上涨个股占 {up_ratio:.0%}。",
    )


def make_snapshot(
    *,
    snapshot_id: str,
    trade_date: str,
    as_of: datetime,
    market_state: MarketState,
    final: bool,
    benchmark_pct: float,
    returns_pct: list[float | int | None],
    expected_count: int,
    source: str,
    source_time: datetime,
    received_at: datetime,
    stale: bool,
    warnings: list[str] | None = None,
    publication_block_reason: str | None = None,
) -> tuple[MarketFeelSnapshot, list[int]]:
    breadth, distribution = compute_breadth(returns_pct, expected_count)
    verdict = classify_verdict(benchmark_pct, breadth, stale=stale)
    if publication_block_reason:
        verdict = Verdict(code="data_pending", reason=publication_block_reason)
    share_allowed = verdict.code != "data_pending" and (final or market_state in {"trading", "lunch"})
    snapshot = MarketFeelSnapshot(
        snapshot_id=snapshot_id,
        trade_date=trade_date,
        as_of=as_of,
        market_state=market_state,
        final=final,
        benchmark=Benchmark(pct=round(float(benchmark_pct), 4)),
        breadth=breadth,
        gap_pp=round(float(benchmark_pct) - breadth.median_pct, 4),
        verdict=verdict,
        data_quality=DataQuality(
            source=source,
            source_time=source_time,
            received_at=received_at,
            stale=stale,
            share_allowed=share_allowed,
            warnings=list(warnings or []),
        ),
    )
    return snapshot, distribution


def midrank_percentile(return_bps: list[int], user_return_pct: float) -> float:
    values = sorted(int(value) for value in return_bps)
    if not values:
        raise ValueError("涨跌分布为空")
    target = round(float(user_return_pct) * 100)
    below = bisect.bisect_left(values, target)
    at_or_below = bisect.bisect_right(values, target)
    equal = at_or_below - below
    return round((below + equal * 0.5) / len(values) * 100, 1)
