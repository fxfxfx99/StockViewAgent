import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient, useMutation } from "@tanstack/react-query";
import { Alert, App, Button, Form, Grid, Input, InputNumber, Layout, Modal, Popconfirm, Radio, Segmented, Space, Table } from "antd";
import PlusOutlined from "@ant-design/icons/es/icons/PlusOutlined";
import ReloadOutlined from "@ant-design/icons/es/icons/ReloadOutlined";
import AppToolbar from "./AppToolbar.jsx";
import { ConfigConsoleButton } from "./ConfigConsole.jsx";
import { useAuth } from "./AuthContext.jsx";
import { client, getApiErrorMessage } from "./api.js";
import { normalizeTrackingSymbol } from "./trackingViewModel.js";
import { shanghaiDateKey } from "./calendarViewModel.js";
import "./Portfolio.css";

const number = (n, digits = 2) => n == null ? "—" : Number(n).toLocaleString("zh-CN", {minimumFractionDigits: digits, maximumFractionDigits: digits});
const percent = n => n == null ? "—" : number(n) + "%";
const amount = n => <span className={n > 0 ? "book-up" : n < 0 ? "book-down" : undefined}>{number(n)}</span>;
const required = [{ required: true, message: "请填写此项" }];
const instrument = (_, r) => <Link to={"/?chart=" + r.symbol}>{r.name || r.symbol}{r.name && <small>{r.symbol}</small>}</Link>;
const sourceNames = { qfq: "前复权", hfq: "后复权", raw: "不复权", unknown: "口径待核" };

function Entry({ onDone, close }) {
  const [form] = Form.useForm();
  const [id] = useState(() => {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    return [...bytes].map(n => n.toString(16).padStart(2, "0")).join("");
  });
  const save = useMutation({
    mutationFn: v => client.post("/portfolio/trades", { ...v, id, symbol: normalizeTrackingSymbol(v.symbol) }),
    onSuccess: onDone, retry: false,
  });
  return <Modal open title="记一笔交易" okText="保存记录" cancelText="取消" onOk={() => form.submit()}
    confirmLoading={save.isPending} onCancel={close} closable={!save.isPending} maskClosable={false}
    cancelButtonProps={{disabled: save.isPending}}>
    <Form layout="vertical" form={form} onFinish={v => save.mutate(v)} disabled={save.isPending}
      initialValues={{ side: "buy", fee: 0, traded_on: shanghaiDateKey() }}>
      <Form.Item name="side" label="交易方向"><Radio.Group optionType="button" buttonStyle="solid"
        options={[{value: "buy", label: "买入"}, {value: "sell", label: "卖出"}]} /></Form.Item>
      <div className="book-entry">
        <Form.Item name="symbol" label="股票代码" rules={[{ validator: (_, v) => normalizeTrackingSymbol(v) ? Promise.resolve() : Promise.reject(new Error("请填写六位代码或完整代码")) }]}>
          <Input placeholder="600519.SS" maxLength={12} />
        </Form.Item>
        <Form.Item name="traded_on" label="交易日期" rules={required}><Input type="date" max={shanghaiDateKey()} /></Form.Item>
        <Form.Item name="shares" label="股数" rules={required}><InputNumber min={1} max={1000000000} precision={0} /></Form.Item>
        <Form.Item name="price" label="成交单价（元）" rules={required}><InputNumber min={0.0001} precision={4} /></Form.Item>
        <Form.Item name="fee" label="税费合计（元）" rules={required}><InputNumber min={0} precision={2} /></Form.Item>
      </div>
      <Form.Item name="reason" label="交易理由" rules={[{required:true, whitespace:true, message:"请记录当时的判断"}]}>
        <Input.TextArea rows={2} maxLength={1000} />
      </Form.Item>
      {save.error && <Alert type="error" message={getApiErrorMessage(save.error)} />}
      <p className="book-note">仅保存个人记录，不提交委托。同一天的交易按录入顺序计算。</p>
    </Form>
  </Modal>;
}

function Risk({ data }) {
  const risk = data.risk;
  return <section className="book-risk">
    <div>
      <h2>行业分布</h2>
      {data.industries.length ? data.industries.map(r => <div key={r.name} className="book-breakdown">
        <span>{r.name}</span><div><i style={{ width: r.weight_pct + "%" }} /></div><strong>{percent(r.weight_pct)}</strong>
      </div>) : <p className="book-note">市值不完整，无法确定权重。</p>}
    </div>
    <div>
      <h2>持仓相关性</h2>
      {risk.reason ? <p className="book-note">{risk.reason}</p> : <>
        <p className="book-note">{risk.start} 至 {risk.end} · {risk.observations} 个共同日收益</p>
        <p>年化波动率 <strong>{percent(risk.volatility_pct)}</strong>　最大回撤 <strong>{percent(risk.drawdown_pct)}</strong></p>
        {risk.pairs.length ? risk.pairs.map(pair => <div className="book-pair" key={pair.a + pair.b}>
          <span>{pair.a}　/　{pair.b}</span><strong>{number(pair.r, 3)}</strong>
        </div>) : <p className="book-note">至少需要两只有波动的股票才能比较。</p>}
      </>}
    </div>
  </section>;
}

function CompactPosition({ row, owned, risk }) {
  return <div className="book-position">
    <div>{instrument(null, row)}<small>{row.as_of || "无本地报价"} {sourceNames[row.adjustment] || row.adjustment}</small></div>
    <dl>
      {owned && <><div><dt>持股</dt><dd>{row.shares}</dd></div>
        <div><dt>含费均价</dt><dd>{number(row.avg_cost, 4)}</dd></div></>}
      <div><dt>收盘价</dt><dd>{number(row.price)}</dd></div>
      {owned && <><div><dt>估算市值</dt><dd>{number(row.value)}</dd></div>
        <div><dt>浮动盈亏</dt><dd>{amount(row.pnl)}</dd></div></>}
      <div><dt>权重</dt><dd>{percent(row.weight_pct)}</dd></div>
      <div><dt>风险贡献</dt><dd>{percent(risk.contributions?.[row.symbol])}</dd></div>
    </dl>
  </div>;
}

function Positions({ data, owned }) {
  const compact = Grid.useBreakpoint().md === false;
  const columns = [
    { title: "股票", render: instrument },
    ...(owned ? [
      { title: "持股", dataIndex: "shares", align: "right" },
      { title: "含费均价", dataIndex: "avg_cost", align: "right", render: v => number(v, 4) },
    ] : []),
    { title: "收盘价", align: "right", render: (_, r) => <>{number(r.price)}<small>{r.as_of} {sourceNames[r.adjustment] || r.adjustment}</small></> },
    ...(owned ? [
      { title: "估算市值", dataIndex: "value", align: "right", render: v => number(v) },
      { title: "浮动盈亏", dataIndex: "pnl", align: "right", render: amount },
    ] : []),
    { title: "权重", dataIndex: "weight_pct", align: "right", render: percent },
    { title: "风险贡献", align: "right", render: (_, row) => percent(data.risk.contributions?.[row.symbol]) },
  ];
  return <>
    <Table rowKey="symbol" dataSource={data.positions} size="small" showHeader={!compact}
      columns={compact ? [{ key: "holding", render: (_, row) => <CompactPosition row={row} owned={owned} risk={data.risk} /> }] : columns}
      pagination={data.positions.length > 15 && { pageSize: 15 }} scroll={compact ? undefined : {x: owned ? 820 : 450}} />
    <Risk data={data} />
    <p className="book-note">以最近最多 120 个共同日收益、当前权重恒定估算，按 252 日年化。风险贡献为各股对组合方差的贡献，可能为负。相关性按从高到低展示前 8 组。除权除息、数据缺口及陈旧报价可能影响结果。</p>
  </>;
}

export default function Portfolio({ userKey }) {
  const { user, authRequired, logout } = useAuth();
  const [mode, setMode] = useState("holdings");
  const [open, setOpen] = useState(false);
  const cache = useQueryClient();
  const { message } = App.useApp();
  const owned = mode === "holdings";
  const query = useQuery({
    queryKey: ["portfolio", userKey, mode],
    queryFn: ({ signal }) => client.get("/portfolio", { params: { mode }, signal }).then(r => r.data),
  });
  const data = query.data;
  const refresh = () => cache.invalidateQueries({ queryKey: ["portfolio", userKey] });
  const cancel = useMutation({ mutationFn: id => client.delete("/portfolio/trades/" + id),
    onSuccess: () => { void refresh(); message.success("已撤销交易记录"); },
    onError: e => message.error(getApiErrorMessage(e)), retry: false });
  return <Layout className="sva-layout book-page">
    <AppToolbar active="portfolio" user={user} authRequired={authRequired} onLogout={logout}
      settingsAction={<ConfigConsoleButton isAdmin={user?.role === "admin"} />} />
    <Layout.Content className="book-main">
      <header><h1>持仓与风险</h1>
        <Space><Button aria-label="重新读取本地记录" icon={<ReloadOutlined />} onClick={refresh} loading={query.isFetching} />
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>记一笔</Button></Space>
      </header>
      <Segmented options={[{label:"我的持仓", value:"holdings"}, {label:"自选等权模拟", value:"watchlist"}]}
        value={mode} onChange={setMode} />
      {query.error && <Alert type="warning" message={getApiErrorMessage(query.error)} />}
      {data && <>
        {owned ? <div className="book-totals">
          <div><span>股票市值估算（元）</span><strong>{number(data.value)}</strong></div>
          <div><span>浮动盈亏（元）</span><strong>{amount(data.pnl)}</strong></div>
          <div><span>累计已实现（元）</span><strong>{amount(data.realized)}</strong></div>
        </div> : <p className="book-note">假设当前自选 A 股等权持有，与个人交易日志分开计算。</p>}
        {data.positions.length ? <Positions data={data} owned={owned} /> : <div className="book-empty">
          <h2>{owned ? "暂无持仓" : "尚未添加自选 A 股"}</h2>
          {owned ? <Button onClick={() => setOpen(true)}>记录买入</Button> : <Link to="/">管理自选股 ↗</Link>}
        </div>}
        {owned && <>
          <h2>交易日志</h2>
          <Table size="small" rowKey="id" dataSource={data.trades} scroll={{x:800}} locale={{emptyText:"暂无交易记录"}}
            columns={[
              {title:"日期", dataIndex:"traded_on"}, {title:"股票", render:instrument},
              {title:"方向", render: (_, r) => r.side === "buy" ? "买入" : "卖出"},
              {title:"股数", dataIndex:"shares"}, {title:"价格", dataIndex:"price"},
              {title:"费用", dataIndex:"fee"}, {title:"已实现", dataIndex:"realized", render:amount},
              {title:"交易理由", dataIndex:"reason", width:"25%"},
              {title:"操作", render: (_, r) => <Popconfirm title="撤销这条记录并重新计算持仓？" okText="撤销" cancelText="取消" onConfirm={() => cancel.mutate(r.id)}>
                <Button type="link" size="small" disabled={cancel.isPending}>撤销</Button></Popconfirm>},
            ]} />
          <p className="book-note">买入含费移动均价，卖出扣除录入的税费。仅计算已录入交易，不自动补记公司行动或现金分红。使用本机日线估值，报价早于最后一笔交易时留空。</p>
        </>}
      </>}
      {open && <Entry close={() => setOpen(false)} onDone={() => { setOpen(false); setMode("holdings"); void refresh(); message.success("交易已记录"); }} />}
    </Layout.Content>
  </Layout>;
}
