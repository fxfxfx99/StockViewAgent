import test from "node:test";
import assert from "node:assert/strict";
import axios from "axios";

const requests = [];
const previousAdapter = axios.defaults.adapter;
axios.defaults.adapter = async (config) => {
  requests.push(config);
  return { data: {}, status: 200, statusText: "OK", headers: {}, config };
};
const api = await import("../src/api.js");
axios.defaults.adapter = previousAdapter;

test("training uses authenticated, cancellable local reads and explicit collection actions", async () => {
  requests.length = 0;
  api.setAuthToken("training-test");
  const signal = new AbortController().signal;
  await api.enableTraining();
  await api.getTrainingCoverage(undefined, { signal });
  await api.getTrainingCoverage("600519", { signal });
  await api.requestTrainingSymbol("600519", "5m");
  assert.deepEqual(requests.map((r) => [r.method, r.url]), [
    ["post", "/training/enable"], ["get", "/training/coverage"],
    ["get", "/training/coverage"], ["post", "/training/collect"],
  ]);
  assert.ok(requests.every((r) => r.headers.Authorization === "Bearer training-test"));
  assert.equal(requests[1].params.symbol, undefined);
  assert.equal(requests[2].signal, signal);
  assert.equal(requests[2].params.symbol, "600519");
  assert.deepEqual(JSON.parse(requests[3].data), { symbol: "600519", interval: "5m" });
  api.setAuthToken("");
});

test("training API carries the decision and version without requesting a full replay", async () => {
  requests.length = 0;
  const id = "session";
  const signal = new AbortController().signal;
  await api.listTrainingSessions({ signal });
  await api.createTrainingSession({ mode: "blind", interval: "1d", days: 60 });
  await api.getTrainingSession(id, { signal });
  await api.stepTrainingSession(id, { target: null, note: "继续观察", version: 0 });
  await api.stepTrainingSession(id, { target: 0, note: "", version: 1 });
  await api.finishTrainingSession(id, 2);
  await api.createTrainingSession({ retry_id: id });
  assert.deepEqual(requests.map((r) => [r.method, r.url]), [
    ["get", "/training/sessions"], ["post", "/training/sessions"],
    ["get", "/training/sessions/session"], ["post", "/training/sessions/session/step"],
    ["post", "/training/sessions/session/step"], ["post", "/training/sessions/session/finish"],
    ["post", "/training/sessions"],
  ]);
  assert.equal(requests[2].signal, signal);
  assert.deepEqual(JSON.parse(requests[3].data), { target: null, note: "继续观察", version: 0 });
  assert.deepEqual(JSON.parse(requests[4].data), { target: 0, note: "", version: 1 });
  assert.deepEqual(JSON.parse(requests[5].data), { version: 2 });
  assert.deepEqual(JSON.parse(requests[6].data), { retry_id: id });
});
