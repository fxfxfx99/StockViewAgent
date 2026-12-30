import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fetchDistribution, fetchHistory, fetchSnapshot } from "./api";

const snapshot = {
  snapshot_id: "test",
  data_quality: { source: "test-source" },
  verdict: { title: "持平" },
  benchmark: { pct: 0 },
  gap_pp: 0,
  breadth: { valid_count: 1, median_pct: 0, p25_pct: 0, p75_pct: 0, up_ratio: 0, coverage: 1 },
};

beforeEach(() => {
  vi.stubGlobal("window", { setTimeout, clearTimeout });
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => vi.unstubAllGlobals());

it("keeps missing snapshots empty and propagates service errors", async () => {
  fetch.mockResolvedValueOnce(new Response(null, { status: 404 }));
  expect(await fetchSnapshot()).toBeNull();
  fetch.mockResolvedValueOnce(new Response(null, { status: 503 }));
  await expect(fetchSnapshot()).rejects.toThrow("503");
});

it("rejects legacy demos and missing prices without rejecting actual zeros", async () => {
  const demo = { ...snapshot, snapshot_id: "demo" };
  fetch.mockResolvedValueOnce(Response.json(demo));
  expect(await fetchSnapshot()).toBeNull();
  fetch.mockResolvedValueOnce(Response.json([
    demo, { ...snapshot, data_quality: { source: "demo" } },
    { ...snapshot, benchmark: { pct: null } }, snapshot,
  ]));
  expect(await fetchHistory()).toEqual([snapshot]);
});

it("rejects distributions from a different snapshot or with missing values", async () => {
  fetch.mockResolvedValueOnce(Response.json({ snapshot_id: "other", return_bps: [0] }));
  expect(await fetchDistribution("test")).toEqual([]);
  fetch.mockResolvedValueOnce(Response.json({ snapshot_id: "test", return_bps: [null] }));
  expect(await fetchDistribution("test")).toEqual([]);
});
