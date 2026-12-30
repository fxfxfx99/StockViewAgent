import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import {
  Alert, App, Button, Checkbox, Drawer, Empty, Input, InputNumber, Layout, Popconfirm, Select,
  Space, Spin, Switch, Table, Tag, Typography,
} from "antd";
import AppToolbar from "./AppToolbar.jsx";
import { ConfigConsoleButton } from "./ConfigConsole.jsx";
import { useAuth } from "./AuthContext.jsx";
import FactorReview from "./FactorReview.jsx";
import { client, getApiErrorMessage } from "./api.js";
import { draft, eligibleSelection, groupFields, groupRows, hasDuplicateConditions, normalizeCodes, templates } from "./stockScreenerModel.js";
import "./StockScreener.css";

const ROOT = "/stock-picker-agents";
const SCREENS = ROOT + "/screens";
const statusLabels = { selected: "入选", excluded: "未入选", missing: "数据不足" };
const tabs = { all: "全部", selected: "入选", entered: "新入选", exited: "已退出", missing: "数据不足" };
const when = ts => new Date(ts * 1000).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
const get = (url, signal) => client.get(url, { signal }).then(res => res.data);
const options = items => items.map(value => ({ value, label: value }));
const YES_NO = [{ label: "是", value: 1 }, { label: "否", value: 0 }];

function Conditions({ value, onChange, fields }) {
  const groups = useMemo(() => groupFields(fields), [fields]);
  const update = (index, changes) => onChange(value.map((c, i) => i === index ? { ...c, ...changes } : c));
  return <>
    {value.map((c, i) => {
      const numbered = "条件 " + (i + 1);
      const binary = fields[c.field]?.binary;
      return <div className="screener-condition" key={i}>
        <Select aria-label={numbered + "指标"} showSearch optionFilterProp="label" popupMatchSelectWidth={300}
          value={c.field} options={groups} onChange={field => update(i, {
            field, op: fields[field].binary ? "=" : ">", value: fields[field].binary ? 1 : 0,
          })} />
        {binary ? <Select aria-label={numbered + "是否"} value={c.value} options={YES_NO}
          onChange={v => update(i, { value: v })} /> :
          <Space.Compact>
            <Select aria-label={numbered + "比较方式"} value={c.op} options={options([">", ">=", "=", "<=", "<"])}
              onChange={op => update(i, { op })} />
            <InputNumber aria-label={numbered + "阈值"} value={c.value} onChange={v => update(i, { value: v })} />
          </Space.Compact>}
        <Button aria-label={"移除" + numbered} type="text" disabled={value.length === 1}
          onClick={() => onChange(value.filter((_, n) => n !== i))}>×</Button>
      </div>;
    })}
    <Button size="small" type="link" disabled={value.length >= 20}
      onClick={() => onChange([...value, { field: "change_5d", op: ">", value: 0 }])}>＋ 添加条件</Button>
  </>;
}

function EvidenceDrawer({ catalog, symbol, close, userKey }) {
  const [codes, setCodes] = useState(symbol ? [symbol] : catalog.watchlist.slice(0, 1));
  const [groups, setGroups] = useState(["daily", "financial", "dividend"]);
  const [log, setLog] = useState([]);
  const queryClient = useQueryClient();
  const normalized = normalizeCodes(codes);
  const valid = normalized.length > 0 && normalized.every(code => /^\d{6}\.(SS|SZ|BJ)$/.test(code));
  const single = valid && normalized.length === 1 ? normalized[0] : "";
  const evidence = useQuery({
    queryKey: ["screener-evidence", userKey, single], enabled: !!single,
    queryFn: ({ signal }) => get(SCREENS + "/evidence/" + encodeURIComponent(single), signal),
  });
  const refresh = useMutation({
    mutationFn: async () => {
      setLog([]);
      for (const code of normalized) {
        const { data } = await client.post(SCREENS + "/evidence", { symbol: code, groups }, { timeout: 300000 });
        setLog(previous => [...previous, code + " · " + data.messages.join("，")]);
        if (data.status === "unconfigured" || data.stop_batch) {
          setLog(previous => [...previous, "已停止本批更新，请检查连接设置。"]);
          break;
        }
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["screener-evidence", userKey] }),
  });
  const busy = refresh.isPending;
  const data = evidence.data;
  return <Drawer title="策略数据" width={560} open onClose={close} closable={!busy} maskClosable={!busy} keyboard={!busy}>
    <p>查询股票会使用当前账户可用的 Tushare 权限。更新后重新扫描，保存的历史结果保持不变。</p>
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Select mode="tags" maxCount={30} maxTagCount={5} style={{ width: "100%" }} disabled={busy} value={codes}
        tokenSeparators={[" ", ",", "，"]} onChange={setCodes} options={options(catalog.watchlist)}
        placeholder="选择自选股或输入 600519.SS" aria-label="更新股票" />
      {!!codes.length && !valid && <Alert type="warning" message="请输入六位代码和 .SS、.SZ 或 .BJ 后缀" />}
      <Checkbox.Group className="screener-checks" options={Object.entries(catalog.groups).map(([value, label]) => ({ label, value }))}
        value={groups} onChange={setGroups} disabled={busy} />
      <Space wrap>
        <Button type="primary" loading={busy} disabled={!valid || !groups.length} onClick={() => refresh.mutate()}>
          {busy ? "正在更新 " + log.length + "/" + normalized.length : "更新 " + normalized.length + " 只股票"}
        </Button>
        <Link to="/setup">连接设置</Link>
      </Space>
      {log.map(line => <div key={line}>{line}</div>)}
      {refresh.error && <Alert type="warning" message={getApiErrorMessage(refresh.error)} />}
      {evidence.error && <Alert type="warning" message={getApiErrorMessage(evidence.error)} />}
      {!single && <Typography.Text type="secondary">选择单只股票可查看已取得的数据和来源。</Typography.Text>}
      {single && data && <>
        <Typography.Text strong>{single} · 当前可用证据</Typography.Text>
        {data.issues?.length > 0 && <Alert type="warning" message={data.issues.join("，")} />}
        {!Object.keys(data.sources).length && <Typography.Text type="secondary">暂无可用的披露或行情数据。</Typography.Text>}
        {Object.entries(data.values).map(([key, val]) => {
          const field = catalog.fields[key];
          if (!field) return null;
          return <div key={key} className="screener-row"><span>{field.label}</span>
            <strong>{field.binary ? (val ? "是" : "否") : val.toLocaleString("zh-CN") + field.unit}</strong></div>;
        })}
        {Object.entries(data.sources).map(([api, source]) => <details key={api}>
          <summary>{api} · {source.date} · 获取于 {when(source.observed_at)}</summary>
          <SourceRows source={source} api={api} />
        </details>)}
      </>}
    </Space>
  </Drawer>;
}

function SourceRows({ source, api }) {
  if (api === "fund_portfolio") return source.periods.map(v => <div key={v.period}>
    <p>{v.period} · {v.funds.length} 只基金披露 · 两期可比 {source.common_funds} 只</p>
    <Table size="small" rowKey="ts_code" dataSource={v.funds} columns={[
      { title: "基金", dataIndex: "ts_code" }, { title: "公告日", dataIndex: "ann_date" },
      { title: "持股数", dataIndex: "amount" },
    ]} />
  </div>);
  if (api === "sw_daily") return <p>{source.industry.l1_name} · {source.start} 至 {source.date}。资金排名仅比较东方财富同名行业。</p>;
  return (source.rows || []).map((row, i) => <p key={i}>{[
    row.end_date || row.trade_date, row.f_ann_date || row.ann_date ? "公告 " + (row.f_ann_date || row.ann_date) : "",
    row.ex_date ? "除息 " + row.ex_date : "", row.exalter, row.reason,
    ...[["cash_div_tax", "税前元/股"], ["buy", "买入元"], ["sell", "卖出元"], ["n_income_attr_p", "归母净利润元"],
      ["n_cashflow_act", "经营现金流元"], ["net_amount", "净买入元"]].filter(([key]) => row[key] != null)
      .map(([key, label]) => label + " " + row[key].toLocaleString("zh-CN")),
  ].filter(Boolean).join(" · ")}</p>);
}

function Results({ run, userKey, openEvidence }) {
  const [tab, setTab] = useState("all");
  const [picked, setPicked] = useState([]);
  const [agent, setAgent] = useState(null);
  const groups = useMemo(() => groupRows(run), [run]);
  const agents = useQuery({ queryKey: ["picker-agents", userKey], queryFn: ({ signal }) => get(ROOT, signal),
    enabled: picked.length > 0 });
  const available = (agents.data?.items || []).filter(item => item.enabled);
  const agentId = agent || available[0]?.id;
  const execute = useMutation({
    mutationFn: async () => (await client.post(ROOT + "/" + encodeURIComponent(agentId) + "/run",
      { symbols: picked }, { timeout: 600000 })).data.result,
  });
  const result = execute.data;
  const columns = [
    { title: "股票", width: 132, render: (_, row) => <Link to={"/?chart=" + encodeURIComponent(row.symbol)}>
      {row.name && row.name !== row.symbol ? <>{row.name}<br /></> : null}{row.symbol}</Link> },
    { title: "结果", width: 96, render: (_, row) => <Tag color={row.status === "selected" ? "green" : row.status === "missing" ? "gold" : "default"}>
      {statusLabels[row.status]}</Tag> },
    { title: "条件核对", render: (_, row) => <>
      <div>{row.reasons.join(" · ")}</div>
      {row.issues?.length > 0 && <Typography.Text type="secondary">{row.issues.join(" · ")}</Typography.Text>}
      {Object.keys(row.sources || {}).length > 0 && <details><summary>数据日期</summary>
        {Object.entries(row.sources).map(([key, item]) => <div key={key}>{key} · {item.date} · 版本 {item.revision_id}</div>)}
      </details>}</> },
    { title: "行情截至", width: 116, render: (_, row) => <>{row.data_as_of || "—"}<br />
      <Button size="small" type="link" onClick={() => openEvidence(row.symbol)}>策略数据</Button></> },
  ];
  return <>
    <div className="screener-row"><h2>扫描结果</h2><Typography.Text type="secondary">
      {when(run.created_at)} · {run.scheduled_day ? "自动" : "手动"}{run.baseline ? " · 首次建立基线" : ""}
    </Typography.Text></div>
    <Space wrap>{Object.entries(tabs).map(([key, label]) => <Button key={key} size="small"
      type={tab === key ? "primary" : "default"} onClick={() => setTab(key)}>{label} {groups[key].length}</Button>)}</Space>
    <Table className="screener-table" rowKey="symbol" dataSource={groups[tab]} columns={columns}
      size="small" scroll={{ x: 655 }} pagination={{ pageSize: 10, showSizeChanger: false }}
      locale={{ emptyText: run.rows.length ? "此分类暂无股票" : "股票池为空，请先添加自选股或采集日线" }}
      rowSelection={{ selectedRowKeys: picked, preserveSelectedRowKeys: true, hideSelectAll: true,
        getCheckboxProps: row => ({ disabled: row.status !== "selected" || execute.isPending || (picked.length >= 30 && !picked.includes(row.symbol)) }),
        onChange: keys => { execute.reset(); setPicked(eligibleSelection(run.rows, keys)); } }} />
    <Space wrap>
      <Typography.Text type="secondary">勾选入选股交给 Agent · {picked.length}/30</Typography.Text>
      {!!picked.length && <>
        <Select aria-label="选股 Agent" style={{ minWidth: 144 }} value={agentId} loading={agents.isLoading}
          disabled={execute.isPending} onChange={id => { setAgent(id); execute.reset(); }}
          options={available.map(a => ({ value: a.id, label: a.name }))} />
        <Popconfirm title="提交勾选的股票？" description="将刷新行情并调用已配置的模型，可能产生费用。"
          onConfirm={() => execute.mutate()} disabled={!agentId}>
          <Button type="primary" disabled={!agentId} loading={execute.isPending}>提交 Agent</Button>
        </Popconfirm>
        <Button type="text" disabled={execute.isPending} onClick={() => { setPicked([]); execute.reset(); }}>清空</Button>
      </>}
    </Space>
    {agents.error && <Alert type="error" message={getApiErrorMessage(agents.error)} />}
    {execute.error && <Alert type="error" message={getApiErrorMessage(execute.error)} />}
    {result && <div className="screener-output">
      <h3>{result.execution_mode === "llm" ? "模型复核" : "模型不可用 · 规则初筛"}</h3>
      {typeof result.summary?.main_logic === "string" && <p>{result.summary.main_logic}</p>}
      {["selected_stocks", "watchlist", "excluded_stocks"].map((key, i) => <div key={key}>
        <strong>{["重点观察", "继续跟踪", "排除"][i]}</strong>
        {Array.isArray(result[key]) && result[key].length ? result[key].map((row, j) => <p key={j}>
          {String(row?.stock_code || "")} {String(row?.stock_name || "")} · {Array.isArray(row?.selection_reasons)
            ? row.selection_reasons.join("，") : String(row?.reason || row?.selection_reasons || "暂无说明")}</p>) : "  无"}
      </div>)}
    </div>}
  </>;
}

function Workspace({ userKey }) {
  const { user, authRequired, logout } = useAuth();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(null);
  const [params] = useSearchParams();
  const [selected, setSelected] = useState(() => params.get("screen") || null);
  const [symbol, setSymbol] = useState(null);
  const queryKey = ["stock-screens", userKey];
  const catalog = useQuery({ queryKey, queryFn: ({ signal }) => get(SCREENS, signal) });
  const items = catalog.data?.items || [];
  const current = items.find(x => x.id === (selected ?? items[0]?.id));
  const value = editing || current?.definition || draft();
  const change = patch => setEditing({ ...value, ...patch });
  const historyKey = ["stock-screen-runs", userKey, current?.id];
  const history = useQuery({
    queryKey: historyKey, enabled: !!current,
    queryFn: ({ signal }) => get(SCREENS + "/" + current.id + "/runs", signal),
  });
  const save = useMutation({
    mutationFn: async scan => {
      const def = { ...value, name: value.name.trim() };
      let screen = current;
      if (!current || editing) {
        screen = (await (current ? client.put(SCREENS + "/" + current.id, def) : client.post(SCREENS, def))).data;
        await queryClient.invalidateQueries({ queryKey });
        setSelected(screen.id);
        setEditing(null);
      }
      if (scan) {
        const { data } = await client.post(SCREENS + "/" + screen.id + "/scan", {}, { timeout: 300000 });
        queryClient.setQueryData(["stock-screen-runs", userKey, screen.id], { items: [data] });
        queryClient.invalidateQueries({ queryKey: ["factor-review", userKey, screen.id] });
      }
    },
    onSuccess: (_, scan) => message.success(scan ? "扫描完成" : "方案已保存"),
  });
  const remove = useMutation({
    mutationFn: () => client.delete(SCREENS + "/" + current.id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey });
      setSelected(null); setEditing(null);
    },
  });
  const run = history.data?.items[0];
  const busy = save.isPending || remove.isPending;
  const duplicate = hasDuplicateConditions(value.conditions);
  const valid = !duplicate && !!value.name.trim() && value.conditions.every(c => Number.isFinite(c.value));
  return <Layout className="sva-layout screener-layout">
    <AppToolbar active="screener" user={user} authRequired={authRequired} onLogout={logout}
      settingsAction={<ConfigConsoleButton isAdmin={user?.role === "admin"} />} />
    <Layout.Content className="screener-content">
      <header className="screener-row"><Typography.Title level={1}>智能选股</Typography.Title>
        <Space wrap><Button disabled={!catalog.data} onClick={() => setSymbol("")}>更新策略数据</Button>
          <Button disabled={busy} onClick={() => { setSelected(""); setEditing(draft()); }}>新建方案</Button></Space></header>
      {catalog.isLoading && <Spin />}
      {catalog.data && selected && !current && <Alert type="warning" message="未找到该选股方案，可切换至已保存的其他方案。" />}
      {[catalog, history, save, remove].map((q, i) => q.error && <Alert key={i} showIcon type="warning" message={getApiErrorMessage(q.error)} />)}
      {catalog.data && <div className="screener-grid">
        <section>
          <div className="screener-row"><h2>筛选方案</h2>
            {current && <Popconfirm title="删除方案和全部扫描记录？" onConfirm={() => remove.mutate()}>
              <Button danger type="text" size="small" disabled={busy}>删除</Button>
            </Popconfirm>}</div>
          {!!items.length && <Select value={current?.id} aria-label="切换已保存方案" disabled={busy} placeholder="选择已保存方案"
            onChange={id => { setSelected(id); setEditing(null); save.reset(); }} style={{ width: "100%", marginBottom: 12 }}
            options={items.map(item => ({ value: item.id, label: item.definition.name }))} />}
          <div className={busy ? "screener-disabled" : ""} inert={busy ? "" : undefined}>
            <Space wrap>{Object.entries(templates).map(([key, template]) => <Button size="small" key={key}
              onClick={() => change({ ...template, mode: "all" })}>{template.name}</Button>)}</Space>
            <label>方案名称<Input value={value.name} maxLength={60} onChange={e => change({ name: e.target.value })} /></label>
            <label>股票池<Select aria-label="股票池" value={value.pool} onChange={pool => change({ pool })} options={[
              { value: "watchlist", label: "自选股 · " + catalog.data.watchlist.length },
              { value: "local", label: "本地日线覆盖 · " + catalog.data.local_count },
            ]} /></label>
            <div className="screener-row"><h3>筛选条件</h3>
              <Select size="small" aria-label="组合方式" value={value.mode} onChange={mode => change({ mode })}
                options={[{ value: "all", label: "全部满足" }, { value: "any", label: "满足任一" }]} /></div>
            <Conditions fields={catalog.data.fields} value={value.conditions} onChange={conditions => change({ conditions })} />
            {duplicate && <Alert type="warning" message="请合并完全相同的筛选条件" />}
            <div className="screener-row"><span>工作日 21:30 自动扫描</span><Switch size="small" aria-label="自动扫描"
              checked={value.scheduled} onChange={scheduled => change({ scheduled })} /></div>
            <p className="screener-note">仅用本地数据，北京时间收盘后运行。财务和持仓等资料需手动更新。</p>
          </div>
          <Space wrap>
            <Button disabled={!valid || busy} onClick={() => save.mutate(false)}>保存方案</Button>
            <Button type="primary" disabled={!valid || busy} loading={save.isPending && save.variables} onClick={() => save.mutate(true)}>
              {current && !editing ? "立即扫描" : "保存并扫描"}</Button>
          </Space>
        </section>
        <section>
          {current && history.isLoading ? <Spin /> : current && run ? <>
            {(!!editing || run.created_at < current.updated_at) && <Alert type="info" message="下方保留上次结果，请重新扫描以应用当前条件。" />}
            <Results key={run.id} run={run} userKey={userKey} openEvidence={setSymbol} />
          </> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={value.pool === "watchlist" && !catalog.data.watchlist.length
            ? "自选股为空，可切换至本地日线覆盖或先添加自选股。" : "保存并扫描后，将在这里展示每只股票的条件核对和名单变化。"}>
            {value.pool === "watchlist" && !catalog.data.watchlist.length && <Link to="/">添加自选股</Link>}
          </Empty>}
          {current && <FactorReview screenId={current.id} userKey={userKey} />}
        </section>
      </div>}
      {catalog.data && symbol !== null && <EvidenceDrawer userKey={userKey} catalog={catalog.data} symbol={symbol} close={() => setSymbol(null)} />}
    </Layout.Content>
  </Layout>;
}

export default function StockScreener({ userKey }) {
  return <Workspace key={userKey} userKey={userKey} />;
}
