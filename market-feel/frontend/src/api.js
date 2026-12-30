const API_ROOT = (import.meta.env.VITE_API_ROOT || "").replace(/\/$/, "");

async function request(path, timeoutMs = 8000) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${API_ROOT}${path}`, {
      signal: controller.signal,
      headers: { Accept: "application/json" },
    });
    if (response.status === 404) return null;
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return await response.json();
  } finally {
    window.clearTimeout(timeout);
  }
}

export async function fetchSnapshot(snapshotId) {
  const path = snapshotId
    ? `/api/v1/market-feel/snapshots/${encodeURIComponent(snapshotId)}`
    : "/api/v1/market-feel/latest";
  const snapshot = await request(path);
  return isMarketSnapshot(snapshot) ? snapshot : null;
}

// Older servers can still return a synthetic snapshot for an empty store.
function isMarketSnapshot(snapshot) {
  return Boolean(snapshot?.snapshot_id && snapshot.snapshot_id !== "demo"
    && snapshot.data_quality?.source && snapshot.data_quality.source !== "demo"
    && snapshot.breadth?.valid_count > 0 && snapshot.verdict?.title
    && [snapshot.benchmark?.pct, snapshot.gap_pp, snapshot.breadth.median_pct,
      snapshot.breadth.p25_pct, snapshot.breadth.p75_pct, snapshot.breadth.up_ratio,
      snapshot.breadth.coverage].every(Number.isFinite));
}

export async function fetchDistribution(snapshotId) {
  const payload = await request(
    `/api/v1/market-feel/snapshots/${encodeURIComponent(snapshotId)}/distribution`,
  );
  const values = payload?.return_bps;
  if (payload?.snapshot_id !== snapshotId || !Array.isArray(values) || !values.every(Number.isFinite)) return [];
  return values;
}

export async function fetchHistory() {
  const items = await request("/api/v1/market-feel/history?limit=30");
  if (!Array.isArray(items)) throw new Error("历史快照读取失败");
  return items.filter(isMarketSnapshot);
}
