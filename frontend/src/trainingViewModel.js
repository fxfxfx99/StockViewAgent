import { normalizeReplayCode } from "./replayViewModel.js";

export const durations = { "1d": [20, 60, 120], "5m": [1, 2, 5] };
export const defaultSetup = { interval: "1d", days: 60, mode: "blind", t_plus_one: true, initial_cash: 100000 };
export const trainingMode = (mode) => mode === "blind" ? "随机盲练" : "自选练习";
export const periodName = (interval) => interval === "1d" ? "日线" : "5 分钟";
export const ruleName = (tPlusOne) => tPlusOne ? "T+1" : "T+0";
export const sessionTitle = (s) => s.mode === "blind" && s.status === "active" ? "随机盲练" : [s.name !== s.symbol && s.name, s.symbol].filter(Boolean).join(" ") || "自选练习";
export const percent = (value, sign = true) => Number.isFinite(value) ? (sign && value > 0 ? "+" : "") + value.toFixed(2) + "%" : "—";
export const color = (value) => value > 0 ? "replay-up" : value < 0 ? "replay-down" : "";
export const number = (value, digits = 2) => Number.isFinite(value) ? value.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits }) : "—";

export function buildSetup({ mode, interval, days, t_plus_one, initial_cash, symbol, start_date }) {
  const config = { mode, interval, days, t_plus_one: interval === "1d" || t_plus_one, initial_cash };
  if (mode === "custom") {
    config.symbol = normalizeReplayCode(symbol);
    if (start_date) config.start_date = start_date;
  }
  return config;
}
export function switchInterval(setup, interval) {
  return { ...setup, interval, days: durations[interval][1], t_plus_one: true, start_date: "" };
}
export function decisionLabel(target) {
  return target == null ? "保持" : target === 0 ? "清仓" : target === 1 ? "满仓" : `${target * 100}%`;
}

export function libraryStatus(row) {
  if (row.status === "running") return "采集中";
  if (row.status === "queued") return "排队中";
  if (!row.enabled) return "自动采集已暂停";
  if (row.retry_at) return "等待重试";
  return "自动采集已开启";
}

export function reviewedAccount(session, reviewStep) {
  if (reviewStep == null) return session.account;
  if (reviewStep > 0) return session.events[reviewStep - 1].account;
  return { cash: session.initial_cash, shares: 0, available: 0, weight: 0, trade_count: 0 };
}
