import { useEffect, useMemo, useState } from "react";
import { formatPct, makeChartBins, tone } from "../marketFeel";

const MIN_BPS = -1000;
const MAX_BPS = 1000;

function xForPct(pct, left, width) {
  const bps = Math.max(MIN_BPS, Math.min(MAX_BPS, Number(pct) * 100));
  return left + ((bps - MIN_BPS) / (MAX_BPS - MIN_BPS)) * width;
}

export default function DistributionChart({ snapshot, distribution }) {
  const [compact, setCompact] = useState(() => (
    typeof window !== "undefined" && window.matchMedia("(max-width: 720px)").matches
  ));
  useEffect(() => {
    const media = window.matchMedia("(max-width: 720px)");
    const update = () => setCompact(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const bins = useMemo(() => makeChartBins(distribution), [distribution]);
  const maxCount = Math.max(1, ...bins.map((bin) => bin.count));
  const width = compact ? 600 : 1000;
  const height = compact ? 350 : 330;
  const plot = compact
    ? { left: 36, top: 72, width: 528, height: 196 }
    : { left: 52, top: 62, width: 910, height: 190 };
  const barGap = 3;
  const barWidth = plot.width / bins.length - barGap;
  const medianX = xForPct(snapshot.breadth.median_pct, plot.left, plot.width);
  const p25X = xForPct(snapshot.breadth.p25_pct, plot.left, plot.width);
  const p75X = xForPct(snapshot.breadth.p75_pct, plot.left, plot.width);
  const ticks = [-10, -5, 0, 5, 10];

  return (
    <section className="distribution-section" aria-labelledby="distribution-title">
      <div className="section-heading-row">
        <h2 id="distribution-title">全A个股涨跌分布</h2>
      </div>
      <div className="chart-wrap">
        <svg
          className="distribution-chart"
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-labelledby="chart-title chart-desc"
        >
          <title id="chart-title">全A个股涨跌幅分布图</title>
          <desc id="chart-desc">
            中位数为 {formatPct(snapshot.breadth.median_pct, false)}，中间百分之五十位于 {formatPct(snapshot.breadth.p25_pct, false)} 到 {formatPct(snapshot.breadth.p75_pct, false)}。
          </desc>
          <rect
            x={Math.min(p25X, p75X)}
            y={plot.top}
            width={Math.max(2, Math.abs(p75X - p25X))}
            height={plot.height}
            fill="var(--info-soft)"
          />
          <line x1={p25X} x2={p25X} y1={plot.top - 4} y2={plot.top + plot.height} className="quartile-line" />
          <line x1={p75X} x2={p75X} y1={plot.top - 4} y2={plot.top + plot.height} className="quartile-line" />
          {bins.map((bin, index) => {
            const x = plot.left + index * (plot.width / bins.length) + barGap / 2;
            const barHeight = (bin.count / maxCount) * (plot.height - 14);
            const midpoint = (bin.lower + bin.upper) / 2;
            const className = midpoint < 0 ? "chart-bar down-bar" : midpoint > 0 ? "chart-bar up-bar" : "chart-bar flat-bar";
            return (
              <rect
                key={`${bin.lower}-${bin.upper}`}
                x={x}
                y={plot.top + plot.height - barHeight}
                width={Math.max(1, barWidth)}
                height={barHeight}
                rx="1"
                className={className}
              />
            );
          })}
          <line x1={plot.left} x2={plot.left + plot.width} y1={plot.top + plot.height} y2={plot.top + plot.height} className="axis-line" />
          <line x1={medianX} x2={medianX} y1={plot.top - 18} y2={plot.top + plot.height} className="median-line" />
          <g transform={`translate(${Math.max(76, Math.min(width - 76, medianX))} ${compact ? 36 : 31})`}>
            <rect x="-70" y="-19" width="140" height="34" rx="6" className="median-label-bg" />
            <text textAnchor="middle" y="4" className="median-label">中位数 {formatPct(snapshot.breadth.median_pct, false)}</text>
          </g>
          {ticks.map((tick) => {
            const x = xForPct(tick, plot.left, plot.width);
            return (
              <g key={tick}>
                <line x1={x} x2={x} y1={plot.top + plot.height} y2={plot.top + plot.height + 7} className="axis-line" />
                <text x={x} y={plot.top + plot.height + 28} textAnchor="middle" className="axis-label">
                  {tick > 0 ? "+" : ""}{tick}%
                </text>
              </g>
            );
          })}
          <text x={plot.left + plot.width / 2} y={height - 12} textAnchor="middle" className="axis-caption">当日涨跌幅</text>
        </svg>
      </div>
      <div className="chart-summary">
        中间 50% 的个股涨跌幅为 <b className={tone(snapshot.breadth.p25_pct)}>{formatPct(snapshot.breadth.p25_pct)}</b> 至 <b className={tone(snapshot.breadth.p75_pct)}>{formatPct(snapshot.breadth.p75_pct)}</b>
      </div>
    </section>
  );
}
