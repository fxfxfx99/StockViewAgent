import { describe, expect, it } from "vitest";
import { calculateMidrank, formatCount, formatPct, readReturnFromHash, snapshotNotice, makeChartBins, publicShareText } from "./marketFeel";


describe("market feel helpers", () => {
  it("uses midrank when returns tie", () => {
    expect(calculateMidrank([-100, 0, 0, 100], 0)).toBe(50);
  });

  it("formats A-share signs", () => {
    expect(formatPct(0.42)).toBe("+0.42%");
    expect(formatPct(-0.31)).toBe("-0.31%");
  });

  it("keeps every observation in a chart bin", () => {
    const bins = makeChartBins([-2000, -100, 0, 100, 2000]);
    expect(bins.reduce((sum, bin) => sum + bin.count, 0)).toBe(5);
  });

  it("distinguishes absent data from real zeroes", () => {
    expect(formatCount(null)).toBe("—");
    expect(formatPct("")).toBe("—");
    expect(formatPct(0)).toBe("0.00%");
    expect(calculateMidrank([0], "")).toBeNull();
    expect(calculateMidrank([], 0)).toBeNull();
    expect(readReturnFromHash("")).toBe("");
    expect(readReturnFromHash("#r=0")).toBe("0");
    expect(readReturnFromHash("#r=101")).toBe("");
    expect(readReturnFromHash("#r=2x")).toBe("");
  });

  it("builds factual share copy", () => {
    const snapshot = {
      benchmark: { name: "指数", pct: 0.42 },
      breadth: { median_pct: -0.31, up_ratio: 0.39 },
      verdict: { title: "指数上涨，个股中位数下跌" },
    };
    expect(publicShareText(snapshot)).toContain("全A中位数 -0.31%");
    expect(publicShareText(snapshot)).not.toContain("股民");
  });
});

describe("snapshot notices", () => {
  const notice = (warnings, share = true, reason = "") => snapshotNotice({
    data_quality: { warnings, share_allowed: share },
    verdict: { code: share ? "broad_rise" : "data_pending", reason },
  });

  it("summarizes archived provider failures without showing diagnostic URLs", () => {
    expect(notice(["主源失败后已降级：Source: https://provider.test error"])).toBe("本次行情来自备用数据源。");
    expect(notice(["https://provider.test error"])).not.toContain("https");
    expect(notice(["样本覆盖不足"])).toBe("样本覆盖不足");
    expect(notice([])).toBe("");
  });

  it("retains the sharing restriction even when the original reason omits it", () => {
    expect(notice([], false, "行情待核实。")).toContain("暂不可分享");
    const reason = "收盘数据待核实，暂不可分享。";
    expect(notice(["主源失败后已降级"], false, reason)).toBe(reason);
  });
});
