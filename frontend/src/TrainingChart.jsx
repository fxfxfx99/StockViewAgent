import { memo, useEffect, useMemo, useState } from "react";
import { Button, Grid, Segmented } from "antd";
import ReactECharts from "echarts-for-react";
import { useThemeMode } from "./ThemeModeProvider.jsx";
import KlineIndicatorControls, { useKlineIndicatorSettings } from "./KlineIndicatorControls.jsx";
import { buildCandleVolumeChartOption, candlePaletteFromStyles, getIndicatorDataHints, getKlineChartHeight } from "./klineChartOption.js";
import useKlineViewport from "./useKlineViewport.js";
import { equityOption, tradeMarkers, trainingCandles } from "./trainingChartModel.js";
import { number, percent } from "./trainingViewModel.js";
import "./TrainingChart.css";

const PERIODS = {
  "1d": [["日 K", "1d"], ["周 K", "1wk"], ["月 K", "1mo"]],
  "5m": [["5 分", "5m"], ["15 分", "15m"], ["30 分", "30m"], ["60 分", "60m"], ["日 K", "1d"]],
};
const chartOptions = { renderer: "canvas" };
const paletteNow = () => candlePaletteFromStyles(getComputedStyle(document.documentElement));

function usePalette() {
  const { mode } = useThemeMode();
  const [palette, setPalette] = useState(paletteNow);
  useEffect(() => {
    const handle = requestAnimationFrame(() => setPalette(paletteNow()));
    return () => cancelAnimationFrame(handle);
  }, [mode]);
  return palette;
}

function volume(value) {
  if (!Number.isFinite(value)) return "—";
  return value >= 1e8 ? (value / 1e8).toFixed(2) + "亿" : value >= 1e4 ? (value / 1e4).toFixed(1) + "万" : String(value);
}

function Quote({ bar, previous }) {
  const change = previous?.c > 0 && Number.isFinite(bar.c) ? (bar.c / previous.c - 1) * 100 : null;
  return <div className="practice-quote">
    <div className={change > 0 ? "replay-up" : change < 0 ? "replay-down" : undefined}>
      <strong>{number(bar.c)}</strong> {percent(change)}
    </div>
    <div className="practice-ohlc">
      <span>开 <b>{number(bar.o)}</b></span><span>高 <b>{number(bar.h)}</b></span>
      <span>低 <b>{number(bar.l)}</b></span><span>量 <b>{volume(bar.v)} 股</b></span>
    </div>
    <span>{bar.label}</span>
  </div>;
}

function CandlePanel({ session, userId, reviewStep }) {
  const compact = !Grid.useBreakpoint().md;
  const baseHeight = compact ? 362 : 414;
  const palette = usePalette();
  const [period, setPeriod] = useState(session.interval);
  const { settings, setSettings } = useKlineIndicatorSettings("replay");
  const candles = useMemo(() => trainingCandles(session, period, reviewStep), [session, period, reviewStep]);
  const visibleBars = settings.display.visibleBars;
  const { onEvents, applyViewport, resetViewport, showAll, revision } = useKlineViewport({
    contextKey: JSON.stringify([userId, session.id, period, reviewStep]), candles, visibleBars,
  });
  const option = useMemo(() => {
    const chart = buildCandleVolumeChartOption({
      candles, compact, baseHeight, palette, indicatorSettings: settings, formatDate: (bar) => bar.label,
      volumeAxisFormatter: volume,
      tooltipExtraLines: (bar) => bar.trades.map((trade) =>
        `${trade.label}　${trade.side === "buy" ? "买入" : "卖出"} ${trade.shares} 股 × ${trade.price.toFixed(2)} 元`),
    });
    if (!chart) return null;
    if (compact) {
      chart.xAxis.at(-1).axisLabel.formatter = (value) =>
        value.includes(" ") ? value.split(" ")[1] : value.replace(/^\d{4}-/, "");
    }
    chart.series[0].markPoint = { silent: true, animation: false, data: tradeMarkers(candles, palette) };
    return applyViewport(chart);
  }, [candles, compact, baseHeight, palette, settings, revision, applyViewport]);
  const hints = useMemo(() => getIndicatorDataHints(candles, settings), [candles, settings]);

  if (!option) return <p className="train-muted">暂无行情，请返回训练列表重试。</p>;
  return <section className="practice-chart" aria-label="已解锁行情">
    <Quote bar={candles.at(-1)} previous={candles.at(-2)} />
    {session.status === "active" && !session.account.shares && session.account.cash < session.candles.at(-1).c * 100 &&
      <div className="practice-cash-hint" role="status">按当前收盘价，资金不足以购买 100 股。可继续观察{session.initial_cash < 1000000 && "，或用 100 万元重新开局"}。</div>}
    <div className="practice-chart-options">
      <Segmented aria-label="训练图表周期" size={compact ? "small" : "middle"} value={period} onChange={setPeriod}
        options={PERIODS[session.interval].map(([label, value]) => ({ label, value }))} />
      <div>
        <Button type="text" size="small" onClick={resetViewport}>最近 {visibleBars} 根</Button>
        <Button type="text" size="small" onClick={showAll}>全部</Button>
      </div>
    </div>
    <KlineIndicatorControls settings={settings} onChange={setSettings} compact={compact} />
    <ReactECharts option={option} onEvents={onEvents} notMerge lazyUpdate opts={chartOptions}
      style={{ height: getKlineChartHeight(baseHeight, settings), width: "100%" }}
      aria-label={`截至${candles.at(-1).label}的 K 线及成交点`} />
    {period !== session.interval || hints.length ? <div className="practice-chart-hints">
      {period !== session.interval && <span>当前周期只合并已解锁行情。</span>}
      {hints.map((hint) => <span key={hint}>{hint}</span>)}
    </div> : null}
  </section>;
}

export const TrainingChart = memo(function TrainingChart(props) {
  return <CandlePanel key={props.session.id} {...props} />;
});

export const EquityChart = memo(function EquityChart({ session }) {
  const palette = usePalette();
  const option = useMemo(() => equityOption(session, palette), [session, palette]);
  return <ReactECharts option={option} notMerge opts={chartOptions} style={{ height: 218, width: "100%" }}
    aria-label="模拟账户与买入持有的资产对比" />;
});
