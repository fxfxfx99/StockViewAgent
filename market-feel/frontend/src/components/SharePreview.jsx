import { formatCount, formatPct, stateLabel, tone } from "../marketFeel";

export default function SharePreview({ snapshot, userReturn, percentile }) {
  return (
    <div className="share-preview" aria-label="分享卡预览">
      <div className="preview-brand">A股体感卡</div>
      <div className="preview-time">{snapshot.trade_date} · {stateLabel(snapshot)}</div>
      <div className="preview-verdict">{snapshot.verdict.title}</div>
      <dl className="preview-metrics">
        <div><dt>{snapshot.benchmark.name}</dt><dd className={tone(snapshot.benchmark.pct)}>{formatPct(snapshot.benchmark.pct)}</dd></div>
        <div><dt>个股中位数</dt><dd className={tone(snapshot.breadth.median_pct)}>{formatPct(snapshot.breadth.median_pct)}</dd></div>
        <div><dt>上涨占比</dt><dd>{(snapshot.breadth.up_ratio * 100).toFixed(0)}%</dd></div>
        <div><dt>有效样本</dt><dd>{formatCount(snapshot.breadth.valid_count)}</dd></div>
      </dl>
      {percentile !== null ? (
        <div className="preview-personal">
          <div>我的收益率<b className={tone(userReturn)}>{formatPct(userReturn)}</b></div>
          <p>全 A 个股分位</p>
          <strong>第<span>{Math.round(percentile)}</span>分位</strong>
        </div>
      ) : null}
    </div>
  );
}
