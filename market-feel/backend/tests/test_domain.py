from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.domain import Verdict, classify_verdict, compute_breadth, make_snapshot, midrank_percentile


SHANGHAI = ZoneInfo("Asia/Shanghai")


def breadth(values):
    return compute_breadth(values, len(values))[0]


@pytest.mark.parametrize(
    ("benchmark", "values", "code"),
    [
        (0.8, [0.4, 0.5, 0.6, 0.7, 0.8], "broad_rally"),
        (-0.8, [-0.4, -0.5, -0.6, -0.7, -0.8], "broad_selloff"),
        (0.5, [-0.8, -0.4, -0.2, 0.1, 0.2], "index_up_breadth_down"),
        (-0.5, [-0.1, 0.1, 0.2, 0.4, 0.8], "index_down_breadth_up"),
        (0.05, [-0.1, -0.05, 0.05, 0.1], "flat"),
        (0.6, [-0.2, 0.0, 0.1, 0.2, 0.4], "mixed"),
    ],
)
def test_six_public_verdicts(benchmark, values, code):
    assert classify_verdict(benchmark, breadth(values)).code == code


def test_low_coverage_and_stale_block_public_verdict():
    low = compute_breadth([1, -1, 0], 10)[0]
    assert classify_verdict(1, low).code == "data_pending"
    assert classify_verdict(1, breadth([1, 1, -1]), stale=True).code == "data_pending"


def test_breadth_ignores_missing_and_returns_sorted_basis_points():
    result, distribution = compute_breadth([1.0, None, float("nan"), -0.5, 0.0], 4)
    assert result.valid_count == 3
    assert result.coverage == 0.75
    assert result.median_pct == 0
    assert distribution == [-50, 0, 100]


def test_midrank_percentile_handles_ties_without_claiming_account_rank():
    assert midrank_percentile([-100, 0, 0, 100], 0) == 50.0
    assert midrank_percentile([-100, 0, 100], -2) == 0.0
    assert midrank_percentile([-100, 0, 100], 2) == 100.0


def test_stale_snapshot_is_not_shareable():
    now = datetime(2026, 11, 23, 11, 30, tzinfo=SHANGHAI)
    snapshot, _ = make_snapshot(
        snapshot_id="20261123-1130",
        trade_date="2026-11-23",
        as_of=now,
        market_state="trading",
        final=False,
        benchmark_pct=0.8,
        returns_pct=[1, 1, 1, -1],
        expected_count=4,
        source="test",
        source_time=now,
        received_at=now,
        stale=True,
    )
    assert snapshot.verdict.code == "data_pending"
    assert snapshot.data_quality.share_allowed is False


def test_publication_gate_blocks_early_open_even_with_full_coverage():
    now = datetime(2026, 11, 23, 9, 33, tzinfo=SHANGHAI)
    snapshot, _ = make_snapshot(
        snapshot_id="20261123-0933",
        trade_date="2026-11-23",
        as_of=now,
        market_state="trading",
        final=False,
        benchmark_pct=0.8,
        returns_pct=[1, 1, 1, -1],
        expected_count=4,
        source="test",
        source_time=now,
        received_at=now,
        stale=False,
        publication_block_reason="09:35 前全市场样本仍在形成，暂不合成或分享结论。",
    )
    assert snapshot.verdict.code == "data_pending"
    assert snapshot.data_quality.share_allowed is False


def test_archived_verdict_keeps_classification_and_uses_current_title():
    verdict = Verdict.model_validate({"code": "broad_rally", "title": "旧标题", "reason": "原记录"})
    assert verdict.model_dump() == {"code": "broad_rally", "title": "个股普涨", "reason": "原记录"}
