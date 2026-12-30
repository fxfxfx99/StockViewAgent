// Bucket ordinals come from the server. A blind chart needs neither dates nor epochs.
export function trainingCandles(session, period, reviewStep = null) {
  const { candles, events, step, interval } = session;
  const visible = Math.min(step, Math.max(0, reviewStep ?? step));
  const warmup = candles.length - step;
  const grouped = [];
  let prior;
  for (let i = 0; i < warmup + visible; i += 1) {
    const bar = candles[i];
    const event = i >= warmup ? events[i - warmup] : null;
    let key = i;
    if (period === "1wk") key = bar.week;
    else if (period === "1mo") key = bar.month;
    else if (interval === "5m") {
      // Samples contain complete 48-bar sessions. Buckets end on the lunch break.
      const size = period === "1d" ? 48 : Number.parseInt(period, 10) / 5;
      key = Math.floor(i / size);
    }
    if (i === 0 || key !== prior) {
      grouped.push({ ...bar, t: i, trades: [], turnover_rate: period === interval ? bar.turnover_rate : null });
      prior = key;
    } else {
      const last = grouped.at(-1);
      last.h = Math.max(last.h, bar.h);
      last.l = Math.min(last.l, bar.l);
      last.c = bar.c;
      last.v = Number.isFinite(last.v) && Number.isFinite(bar.v) ? last.v + bar.v : null;
      last.amount = Number.isFinite(last.amount) && Number.isFinite(bar.amount) ? last.amount + bar.amount : null;
      last.label = bar.label;
    }
    if (event?.trade) grouped.at(-1).trades.push({ ...event.trade, label: event.label });
  }
  if (interval === "5m" && period === "1d") {
    for (const bar of grouped) bar.label = bar.label.split(" ")[0];
  }
  return grouped;
}

export function tradeMarkers(candles, palette) {
  const markers = [];
  candles.forEach(({ trades, h, l }, index) => {
    for (const side of new Set(trades.map((trade) => trade.side))) {
      const buy = side === "buy";
      markers.push({
        coord: [index, buy ? l : h],
        symbol: "circle", symbolSize: 18, symbolOffset: [0, buy ? 12 : -12],
        itemStyle: { color: buy ? palette.up : palette.down },
        label: { show: true, color: "#fff", formatter: buy ? "买" : "卖", fontSize: 10, fontWeight: 600 },
      });
    }
  });
  return markers;
}

export function equityOption(session, colors) {
  const start = session.initial_cash;
  const line = (name, field, color, dashed) => ({
    name, type: "line", showSymbol: session.step === 0, symbolSize: 6,
    data: [start, ...session.events.map((event) => event.account[field])],
    itemStyle: { color }, lineStyle: { width: 2, type: dashed ? "dashed" : "solid" },
  });
  return {
    animation: false, textStyle: { color: colors.muted },
    grid: { top: 44, bottom: 32, left: 65, right: 16 },
    tooltip: { trigger: "axis", confine: true, backgroundColor: colors.surface, borderColor: colors.line,
      textStyle: { color: colors.text }, valueFormatter: (v) => Number.isFinite(v) ? v.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) + " 元" : "—" },
    legend: { top: 2, itemHeight: 9, textStyle: { color: colors.muted } },
    xAxis: { type: "category", boundaryGap: false, data: ["开局", ...session.events.map((e) => e.close_label ?? e.label)],
      axisLabel: { hideOverlap: true, fontSize: 11 }, axisLine: { lineStyle: { color: colors.line } } },
    yAxis: { type: "value", scale: true, splitNumber: 4,
      splitLine: { lineStyle: { color: colors.grid, type: "dashed" } },
      axisLabel: { fontSize: 11, formatter: (v) => v.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) } },
    series: [line("我的资产", "equity", colors.accent, false), line("买入持有", "benchmark_equity", colors.muted, true)],
  };
}
