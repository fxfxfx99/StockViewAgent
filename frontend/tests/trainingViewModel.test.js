import test from "node:test";
import assert from "node:assert/strict";
import { buildSetup, defaultSetup, sessionTitle, switchInterval, reviewedAccount, decisionLabel, libraryStatus, percent } from "../src/trainingViewModel.js";

test("blind sessions and new random rounds discard all identifying inputs", () => {
  const custom = { ...defaultSetup, mode: "custom", symbol: "600519.SH", start_date: "2020-12-03" };
  assert.deepEqual(buildSetup(custom), { ...custom, symbol: "600519" });
  const blind = { ...custom, mode: "blind", id: "sample", name: "example", status: "active", account: {} };
  assert.deepEqual(buildSetup(blind), defaultSetup);
  assert.equal(sessionTitle(blind), "随机盲练");
  assert.equal(sessionTitle({ ...blind, status: "finished" }), "example 600519.SH");
  assert.equal(buildSetup({ ...custom, symbol: "600519.SZ" }).symbol, "");
});

test("interval switches reset length, execution date and trading rule", () => {
  const minute = switchInterval({ ...defaultSetup, start_date: "2023-06-05" }, "5m");
  assert.equal(minute.days, 2);
  assert.equal(minute.start_date, "");
  assert.equal(minute.t_plus_one, true);
  assert.equal(buildSetup({ ...minute, t_plus_one: false }).t_plus_one, false);
  const daily = switchInterval({ ...minute, t_plus_one: false }, "1d");
  assert.deepEqual(buildSetup(daily), defaultSetup);
  assert.equal(buildSetup({ ...daily, t_plus_one: false }).t_plus_one, true);
});

test("review displays holdings immediately before the selected decision", () => {
  const session = { initial_cash: 100000, events: [{ account: { shares: 100 } }, { account: { shares: 200 } }], account: { shares: 200 } };
  assert.equal(reviewedAccount(session, 0).cash, 100000);
  assert.equal(reviewedAccount(session, 0).shares, 0);
  assert.equal(reviewedAccount(session, 1).shares, 100);
  assert.equal(reviewedAccount(session, null).shares, 200);
});

test("hold and clear are distinct, percentages are not rescaled", () => {
  assert.deepEqual([null, 0, 0.25, 0.5, 0.75, 1].map(decisionLabel), ["保持", "清仓", "25%", "50%", "75%", "满仓"]);
  assert.equal(percent(4.26), "+4.26%");
  assert.equal(percent(-2.1), "-2.10%");
  assert.equal(percent(3, false), "3.00%");
  assert.equal(percent(null), "—");
});

test("training data distinguishes disabled source, active work and cooldown", () => {
  assert.equal(libraryStatus({ enabled: false, status: "queued" }), "排队中");
  assert.equal(libraryStatus({ enabled: false, status: "running" }), "采集中");
  assert.equal(libraryStatus({ enabled: false }), "自动采集已暂停");
  assert.equal(libraryStatus({ enabled: true, retry_at: "2026-01-01" }), "等待重试");
});
