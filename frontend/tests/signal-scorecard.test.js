import test from "node:test";
import assert from "node:assert/strict";
import axios from "axios";
import { scoreValue, excludedText } from "../src/signalScorecardModel.js";

test("scorecard displays missing observations separately from zero and labels exclusions", () => {
  assert.equal(scoreValue(null), "—");
  assert.equal(scoreValue(0), "0.00%");
  assert.equal(scoreValue(0.375, " 个百分点"), "+0.38 个百分点");
  assert.equal(scoreValue(-2), "-2.00%");
  assert.equal(scoreValue(30, "%", false), "30.00%");
  assert.equal(excludedText(), "");
  assert.equal(excludedText({ historical: 1, neutral: 0, duplicate: 2 }), "历史回看 1 条 · 同股同策略同日重复保存 2 条");
});

test("opinion scorecards and trade review use account-scoped cancellable reads", async () => {
  const requests = [];
  const previous = axios.defaults.adapter;
  axios.defaults.adapter = async config => {
    requests.push(config);
    return { data: { items: [] }, status: 200, statusText: "OK", headers: {}, config };
  };
  const api = await import("../src/api.js");
  axios.defaults.adapter = previous;
  const signal = new AbortController().signal;
  api.setAuthToken("score-test");
  const params = { horizon_days: 60, strategy_id: "quality_growth", page: 2 };
  assert.deepEqual(await api.getSignalScorecard(params, { signal }), { items: [] });
  await api.getTrainingReview("a/b", { signal });
  assert.deepEqual(requests.map(item => item.url), ["/decision-signals/scorecard", "/training/sessions/a%2Fb/review"]);
  assert.deepEqual(requests[0].params, params);
  assert.ok(requests.every(item => item.method === "get" && item.signal === signal && item.headers.Authorization === "Bearer score-test"));
  api.setAuthToken("");
});
