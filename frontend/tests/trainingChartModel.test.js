import test from "node:test";
import assert from "node:assert/strict";
import { equityOption, tradeMarkers, trainingCandles } from "../src/trainingChartModel.js";
import { buildCandleVolumeChartOption } from "../src/klineChartOption.js";

function sample(n, step, interval) {
  return {
    interval, step, initial_cash: 100000,
    candles: Array.from({ length: n + step }, (_, i) => ({
      o: 10 + i, c: 11 + i, l: 9 + i, h: 12 + i, v: 100,
      week: Math.floor(i / 5), month: Math.floor(i / 20), label: `第${Math.floor(i / 48) + 1}日 ${i}`,
    })),
    events: Array.from({ length: step }, (_, i) => ({
      step: i + 1, label: `第${i + 1}日`,
      trade: i < 2 ? { side: i === 0 ? "buy" : "sell", shares: 100, price: 10 } : null,
      account: { equity: 100010 + i, benchmark_equity: 100020 + i },
    })),
  };
}

test("trained chart at decision time excludes later prices, indicators and trades", () => {
  const before = sample(60, 3, "1d");
  const after = structuredClone(before);
  after.candles.at(-1).h = 2000;
  after.events.at(-1).trade = { side: "sell" };
  for (const period of ["1d", "1wk", "1mo"]) {
    const bars = trainingCandles(before, period, 1);
    assert.deepEqual(bars, trainingCandles(after, period, 1));
    assert.equal(bars.at(-1).v, 100);
    assert.equal(bars.at(-1).trades.length, 1);
    const option = buildCandleVolumeChartOption({ candles: bars, formatDate: (c) => c.label });
    assert.equal(option.xAxis[0].data.length, bars.length);
    assert.equal(option.series[0].data.at(-1)[3], 72);
    assert.equal(tradeMarkers(bars, {}).length, 1);
    assert.equal(tradeMarkers(trainingCandles(before, period, 0), {}).length, 0);
    assert.equal(tradeMarkers(trainingCandles(before, period), {}).length, 2);
  }
});

test("5m aggregates respect lunch, trading day boundaries and unfinished intervals", () => {
  const session = sample(96, 25, "5m");
  for (const [interval, size] of [["5m", 1], ["15m", 3], ["30m", 6], ["60m", 12]]) {
    const bars = trainingCandles(session, interval);
    assert.equal(bars.length, 120 / size + 1);
    assert.equal(bars.at(-2).v, 100 * size);
    assert.equal(bars.at(-1).o, 130);
    assert.equal(bars.at(-1).v, 100);
  }
  const bars = trainingCandles(session, "1d");
  assert.equal(bars.length, 3);
  assert.equal(bars.at(-1).label, "第3日");
  assert.equal(bars.at(-1).v, 2500);
  assert.equal(bars.at(-1).trades.length, 2);
  assert.equal(bars.at(-1).h, 132);
});

test("traded value includes only revealed bars and missing values stay missing", () => {
  const session = sample(60, 3, "1d");
  Object.assign(session.candles[60], { amount: 3000, turnover_rate: 0.4 });
  Object.assign(session.candles[61], { amount: 2000, turnover_rate: 0.5 });
  assert.equal(trainingCandles(session, "1d", 1).at(-1).turnover_rate, 0.4);
  assert.equal(trainingCandles(session, "1wk", 1).at(-1).amount, 3000);
  assert.equal(trainingCandles(session, "1wk", 2).at(-1).amount, 5000);
  assert.equal(trainingCandles(session, "1wk", 2).at(-1).turnover_rate, null);
  assert.equal(trainingCandles(session, "1wk", 3).at(-1).amount, null);
});

test("equity comparison begins at equal capital and uses only decision valuations", () => {
  const session = sample(60, 2, "1d");
  const option = equityOption(session, {});
  assert.deepEqual(option.series[0].data, [100000, 100010, 100011]);
  assert.deepEqual(option.series[1].data, [100000, 100020, 100021]);
  assert.deepEqual(option.xAxis.data, ["开局", "第1日", "第2日"]);
});
