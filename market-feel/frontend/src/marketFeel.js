const SHANGHAI_TIME = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const FULL_SHANGHAI_TIME = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

export function formatPct(value, signed = true) {
  const number = value == null || String(value).trim() === "" ? NaN : Number(value);
  if (!Number.isFinite(number)) return "—";
  const sign = signed && number > 0 ? "+" : "";
  return `${sign}${number.toFixed(2)}%`;
}

export function formatCount(value) {
  const number = value == null || String(value).trim() === "" ? NaN : Number(value);
  return Number.isFinite(number) ? Math.round(number).toLocaleString("zh-CN") : "—";
}

export function tone(value) {
  const number = value == null || String(value).trim() === "" ? NaN : Number(value);
  return number > 0 ? "up" : number < 0 ? "down" : "flat";
}

export function stateLabel(snapshot) {
  if (snapshot.final) return "收盘定稿";
  return {
    preopen: "盘前",
    trading: "盘中快照",
    lunch: "午间快照",
    closed: "最近快照",
  }[snapshot.market_state] || "市场快照";
}

export function compactTime(value) {
  return SHANGHAI_TIME.format(new Date(value)).replace("/", "-");
}

export function fullTime(value) {
  return FULL_SHANGHAI_TIME.format(new Date(value)).replaceAll("/", "-");
}

export function snapshotNotice({ data_quality: quality, verdict }) {
  // Archived warnings may contain whole provider exception chains and URLs.
  const concise = (text, fallback) => {
    if (!text || typeof text !== "string") return fallback;
    if (text.startsWith("主源失败后已降级")) return "本次行情来自备用数据源。";
    return text.length > 80 || /https?:\/\/|\n|Traceback|Error:/i.test(text) ? fallback : text;
  };
  if (!quality.share_allowed) {
    const pending = "行情待核实，暂不可分享。";
    const reason = verdict.code === "data_pending" ? concise(verdict.reason, pending) : pending;
    return reason.includes("分享") ? reason : `${reason} 暂不可分享。`;
  }
  return quality.warnings?.length ? concise(quality.warnings[0], "部分行情来源异常。") : "";
}

export function calculateMidrank(returnBps, userReturnPct) {
  if (!Array.isArray(returnBps) || returnBps.length === 0) return null;
  if (userReturnPct == null || String(userReturnPct).trim() === "") return null;
  const target = Math.round(Number(userReturnPct) * 100);
  if (!Number.isFinite(target)) return null;
  let below = 0;
  let equal = 0;
  for (const value of returnBps) {
    if (value < target) below += 1;
    else if (value === target) equal += 1;
    else break;
  }
  return ((below + equal * 0.5) / returnBps.length) * 100;
}

export function readReturnFromHash(hash = window.location.hash) {
  const raw = new URLSearchParams(hash.slice(1)).get("r");
  if (!raw || !/^-?\d+(?:\.\d+)?$/.test(raw)) return "";
  const value = Number(raw);
  return value >= -100 && value <= 100 ? String(value) : "";
}

export function writeReturnToHash(value) {
  const params = new URLSearchParams(window.location.hash.slice(1));
  if (Number.isFinite(value)) params.set("r", value.toFixed(2));
  else params.delete("r");
  const hash = params.toString();
  window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${hash ? `#${hash}` : ""}`);
}

export function snapshotIdFromPath() {
  const match = window.location.pathname.match(/^\/s\/([A-Za-z0-9_-]+)$/);
  return match?.[1] || null;
}

export function sharePath(snapshot, userReturn = null) {
  const hash = Number.isFinite(userReturn) ? `#r=${Number(userReturn).toFixed(2)}` : "";
  return `${window.location.origin}/s/${encodeURIComponent(snapshot.snapshot_id)}${hash}`;
}

export function makeChartBins(returnBps, count = 31) {
  const values = Array.isArray(returnBps) ? returnBps : [];
  const min = -1000;
  const max = 1000;
  const step = (max - min) / count;
  const bins = Array.from({ length: count }, (_, index) => ({
    lower: min + index * step,
    upper: index === count - 1 ? max + 1 : min + (index + 1) * step,
    count: 0,
  }));
  for (const value of values) {
    const clamped = Math.max(min, Math.min(max, Number(value)));
    const index = Math.min(count - 1, Math.max(0, Math.floor((clamped - min) / step)));
    bins[index].count += 1;
  }
  return bins;
}

export function publicShareText(snapshot) {
  return `${snapshot.verdict.title}｜${snapshot.benchmark.name} ${formatPct(snapshot.benchmark.pct)}，全A中位数 ${formatPct(snapshot.breadth.median_pct)}，上涨占比 ${(snapshot.breadth.up_ratio * 100).toFixed(0)}%`;
}
