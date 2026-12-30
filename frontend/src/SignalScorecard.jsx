import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Pagination, Select, Spin } from "antd";
import { Link } from "react-router-dom";
import { useAuth } from "./AuthContext.jsx";
import { getSignalScorecard } from "./api.js";
import { qk } from "./hooks/queryKeys.js";
import { trackingTime } from "./trackingViewModel.js";
import { scoreValue, excludedText } from "./signalScorecardModel.js";
import "./SignalScorecard.css";

const intervals = [5, 10, 20, 60, 120].map(value => ({ value, label: value + " 个交易日" }));

function Observation({ item }) {
  const { outcome: result, versions } = item;
  const evaluated = result.status === "evaluated";
  const details = [versions.knowledge_version && "知识 " + versions.knowledge_version,
    versions.rag_config_version && "检索 v" + versions.rag_config_version, versions.model_version].filter(Boolean);
  return <li>
    <div className="signal-title">
      <strong>{item.symbol} · {item.strategy} · {item.direction === "bullish" ? "偏多" : "偏空"}</strong>
      <Link to={"/today?thesis=" + encodeURIComponent(item.thesis_id)}>查看原判断与证据</Link>
    </div>
    {evaluated ? <p>
      {result.direction_correct ? "方向命中" : "方向未命中"} · 个股 {scoreValue(result.return_pct)}
      {result.benchmark_return_pct == null ? " · 缺少同期沪深 300" :
        <> · 沪深 300 {scoreValue(result.benchmark_return_pct)} · 相差 {scoreValue(result.excess_return_pct, " 个百分点")}</>}
    </p> : <p>{result.status === "pending" ? "待观察" : "数据不足"} · {result.reason}</p>}
    <details className="signal-details">
      <summary>{trackingTime(item.created_at)} 保存{evaluated ? " · " + result.start_date + " 至 " + result.end_date : ""} · 查看口径</summary>
      {evaluated ? <>
        <p>开盘 {result.base_price} 元，期末收盘 {result.end_price} 元 · {result.source.source} · {result.source.basis}</p>
        {result.benchmark && <p>同期指数从 {result.benchmark_open} 至 {result.benchmark_close} · {result.benchmark.source}</p>}
      </> : null}
      {details.length ? <p>{details.join(" · ")}</p> : null}
      <p>最近检查 {trackingTime(item.checked_at)}（北京）</p>
    </details>
  </li>;
}

export default function SignalScorecard({ strategyId, longTerm = true }) {
  const { user } = useAuth();
  const [days, setDays] = useState(20);
  const [choice, setChoice] = useState("");
  const [page, setPage] = useState(1);
  const selected = strategyId || choice;
  const params = { strategy_id: selected || undefined, horizon_days: days, page, limit: 5 };
  const query = useQuery({
    queryKey: [...qk.tracking(user?.id), "scorecard", params],
    queryFn: ({ signal }) => getSignalScorecard(params, { signal }),
    enabled: user?.id != null, staleTime: 15_000,
  });
  const data = query.data;
  const excluded = excludedText(data?.excluded);
  return <details className="signal-scorecard" open={strategyId ? true : undefined}>
    <summary>观点成绩单
      <span>{data?.total ? `${days} 日 · 已评估 ${data.evaluated} 条 · 待观察 ${data.pending} 条 · 数据不足 ${data.unavailable} 条`
        : query.isError ? "读取失败" : query.isPending ? "正在读取" : "查看已保存的策略观点"}</span>
    </summary>
    <div className="signal-controls">
      {!strategyId && <Select aria-label="按策略筛选" value={choice} onChange={value => { setChoice(value); setPage(1); }}
        options={[{ value: "", label: "全部策略" }, ...(data?.strategies || []).map(s => ({ value: s.id, label: s.name }))]} />}
      <Select aria-label="观点观察期" value={days} options={longTerm ? intervals : intervals.slice(0, 3)}
        onChange={value => { setDays(value); setPage(1); }} />
      <span>从保存后的下一次有效开盘起算。60、120 日仅统计中长期策略。</span>
    </div>
    {query.isError && <Alert type="warning" message="成绩单暂时无法读取" action={<Button size="small" onClick={() => query.refetch()}>重试</Button>} />}
    {query.isPending && <Spin size="small" aria-label="读取观点成绩单" />}
    {data && <>
      {data.total ? <>
        <dl className="signal-stats">
          <div><dt>方向命中</dt><dd>{data.hits} / {data.evaluated} {data.evaluated > 0 && "（" + scoreValue(data.hit_rate_pct, "%", false) + "）"}</dd></div>
          <div><dt>个股平均涨跌幅</dt><dd>{scoreValue(data.mean_return_pct)}</dd></div>
          <div><dt>相对沪深 300 的平均差值 · {data.benchmark_count} 条</dt><dd>{scoreValue(data.mean_excess_pct, " 个百分点")}</dd></div>
        </dl>
        <ul className="signal-records">{data.items.map(item => <Observation key={item.thesis_id} item={item} />)}</ul>
        {data.total > data.limit && <Pagination size="small" current={page} total={data.total} pageSize={data.limit} showSizeChanger={false} onChange={setPage} />}
      </> : <p>该范围暂无可评估观点。在<Link to="/">关注个股</Link>中，将当前偏多或偏空的策略观点保存为关注判断。</p>}
      {excluded && <p className="signal-note">未计入统计 · {excluded}</p>}
      <p className="signal-note">只统计主动保存的规则观点。偏多后上涨、偏空后下跌算命中。涨跌幅按复权价原方向计算，未扣费。样本可能重叠，不能据此推断实际收益。</p>
      <p className="signal-note">每日跟踪扫描会更新结果，也可在<Link to="/today">今日变化</Link>点击“检查本地变化”。交易日来自本地指数日线，缺失时可能延后。</p>
    </>}
  </details>;
}
