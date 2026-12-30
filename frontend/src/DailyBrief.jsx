import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Segmented, Spin, Tag } from "antd";
import { client, getApiErrorMessage } from "./api.js";
import { qk } from "./hooks/queryKeys.js";
import { CHANGE_LABELS } from "./trackingViewModel.js";
import { shanghaiDateKey } from "./calendarViewModel.js";

const labels = { ...CHANGE_LABELS, monitor: "监控提醒", screen: "选股变化" };

function BriefRow({ item, openThesis }) {
  const path = item.plan ? "/monitor?plan=" + encodeURIComponent(item.plan)
    : item.screen ? "/screener?screen=" + encodeURIComponent(item.screen)
    : item.symbol ? "/?chart=" + encodeURIComponent(item.symbol) : null;
  return <li>
    <Tag color={item.type === "review_due" ? "orange" : undefined}>{labels[item.type] || "资料变化"}</Tag>
    <div>{item.symbol && <span className="tracking-date">{item.symbol}　</span>}
      {item.thesis ? <button className="brief-link" onClick={() => openThesis(item.thesis)}>{item.title}</button>
        : path ? <Link to={path}>{item.title}</Link> : <strong>{item.title}</strong>}
      <p>{item.summary}</p>
    </div>
  </li>;
}

export default function DailyBrief({ userKey, openThesis }) {
  const [offset, setOffset] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const { data, isPending, error } = useQuery({
    queryKey: [...qk.tracking(userKey), "brief", shanghaiDateKey(), offset],
    queryFn: ({ signal }) => client.get("/portfolio/brief", { params: { offset }, signal }).then(r => r.data),
    enabled: userKey != null, refetchInterval: 60_000,
  });
  const items = data?.items || [];
  return <section className="tracking-brief" aria-label="每日投资简报">
    <div className="tracking-between">
      <strong>每日投资简报　<span className="tracking-date">{data?.date}　{data && data.count + " 项"}</span></strong>
      <Segmented size="small" value={offset} onChange={v => { setExpanded(false); setOffset(v); }}
        options={[{ label: "今日", value: 0 }, { label: "昨日", value: 1 }]} />
    </div>
    {error && <Alert type="warning" message={getApiErrorMessage(error)} />}
    {isPending ? <Spin size="small" /> : items.length ? <>
      <ol>{items.slice(0, expanded ? 50 : 3).map((item, i) => <BriefRow key={i} item={item} openThesis={openThesis} />)}</ol>
      {items.length > 3 && <Button size="small" onClick={() => setExpanded(!expanded)}>{expanded ? "收起" : "展开前 " + items.length + " 项"}</Button>}
    </> : !error && <p>本地暂未记录当日变化。可查看<Link to="/monitor">监控计划</Link>或<Link to="/screener">智能选股</Link>。</p>}
  </section>;
}
