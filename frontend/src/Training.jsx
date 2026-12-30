import { useEffect, useRef, useState } from "react";
import { Alert, App, AutoComplete, Button, DatePicker, Input, Popconfirm, Segmented, Spin, Tag } from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import dayjs from "dayjs";
import { TrainingChart, EquityChart } from "./TrainingChart.jsx";
import { buildSetup, color, decisionLabel, defaultSetup, durations, libraryStatus, number, percent, periodName, reviewedAccount, ruleName, sessionTitle, switchInterval, trainingMode } from "./trainingViewModel.js";
import { formatDataSize } from "./localDataViewModel.js";
import * as api from "./api.js";
import "./Training.css";

function Choice({ label, options, value, onChange }) {
  return <div className="train-choice"><strong>{label}</strong>
    <Segmented aria-label={label} block options={options} value={value} onChange={onChange} />
  </div>;
}

function StockInput({ value, onChange }) {
  const [term, setTerm] = useState("");
  const [options, setOptions] = useState([]);
  useEffect(() => {
    if (!term.trim()) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const result = await api.searchStocks(term.trim(), 10);
        if (active) setOptions((result.items || []).map((row) => ({
          value: row.code || row.symbol, label: [row.code || row.symbol, row.name].join(" "),
        })));
      } catch {
        if (active) setOptions([]);
      }
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [term]);
  return <div className="train-choice">
    <label htmlFor="train-symbol">股票代码或简称</label>
    <AutoComplete id="train-symbol" placeholder="6 位代码或简称" value={value || ""}
      options={term ? options : []} allowClear onSearch={setTerm} onSelect={() => setTerm("")} onChange={onChange} />
  </div>;
}

function Library({ coverage, isAdmin, refresh }) {
  return <section className="replay-panel train-block">
    <div className="train-row"><h2>本地训练库</h2><Button size="small" type="text" loading={coverage.isFetching} onClick={refresh}>刷新</Button></div>
    {coverage.isPending && <Spin />}
    {coverage.isError && <Alert type="error" message={api.getApiErrorMessage(coverage.error)} />}
    {coverage.data?.items.map((row) => <div key={row.interval} className="train-library">
      <div className="train-row"><strong>{periodName(row.interval)}</strong><span>{libraryStatus(row)}</span></div>
      {row.bars > 0 && <div>{number(row.symbols, 0)} 只股票 · {number(row.bars, 0)} 根 K 线</div>}
      <div className="train-muted">{[
        row.start_date && row.end_date && `${row.start_date} 至 ${row.end_date}`,
        row.total_symbols > 0 && `本轮已处理 ${row.completed_symbols ?? "—"}/${row.total_symbols}`,
        row.failed > 0 && `${row.failed} 只采集失败`,
        row.pending > 0 && `待补采 ${row.pending} 只`,
      ].filter(Boolean).join(" · ")}</div>
    </div>)}
    <p className="train-caption">
      {coverage.data?.size_bytes > 0 && <>占用 {formatDataSize(coverage.data.size_bytes)}。 </>}
      {isAdmin ? <Link to="/data?tab=collection">管理采集</Link> : coverage.data && !coverage.data.items.some((item) => item.bars) && "请联系管理员补采行情。"}
    </p>
  </section>;
}

function trainingAvailability(setup, query, selected) {
  const { mode, symbol, days, interval } = setup;
  if (mode === "custom" && !symbol) return "输入 6 位股票代码或从列表选择";
  if (query.isError) return "行情范围读取失败，请刷新。";
  if (query.isPending) return "正在读取训练库…";
  if (selected?.samples?.[days] > 0) return `可选起点 ${number(selected.samples[days], 0)} 个`;
  if (durations[interval].some((d) => d < days && selected?.samples?.[d] > 0)) return "连续行情不足，请缩短训练时长。";
  if (selected?.status === "queued") return `${periodName(interval)}行情排队中，请等待采集。`;
  if (selected?.status === "running" || selected?.pending > 0) return `${periodName(interval)}行情采集中，请稍候。`;
  return "连续行情不足，请更换周期或补采行情。";
}

function Setup({ isAdmin, coverage, start, busy, userId }) {
  const [config, setConfig] = useState(defaultSetup);
  const update = (patch) => setConfig((old) => ({ ...old, ...patch }));
  const setup = buildSetup(config);
  const { days, interval, mode, symbol } = setup;
  const minute = interval === "5m";
  const custom = mode === "custom";
  const single = useQuery({
    queryKey: ["training", userId, "coverage", symbol],
    queryFn: ({ signal }) => api.getTrainingCoverage(symbol, { signal }),
    enabled: Boolean(symbol), staleTime: 0, refetchInterval: 12_000,
  });
  const summary = custom ? single.data : coverage.data;
  const selected = summary?.items.find((item) => item.interval === interval);
  const samples = selected?.samples?.[days];
  const { message } = App.useApp();
  const supplement = useMutation({
    mutationFn: ({ symbol, interval }) => api.requestTrainingSymbol(symbol, interval),
    onSuccess: ({ status }) => {
      message.info(status === "cooldown" ? "已登记补采，来源冷却结束后重试。" : "已提交补采，后台处理后将自动更新。");
      if (symbol) single.refetch();
      coverage.refetch();
    },
    onError: (err) => message.error(api.getApiErrorMessage(err)),
  });
  return <div className="train-setup">
    <section className="replay-panel train-block">
      <h2>新建训练</h2>
      <div className="train-options">
        <Choice label="练习方式" value={mode} options={[{ value: "blind", label: "随机盲练" }, { value: "custom", label: "自选练习" }]} onChange={(mode) => update({ mode })} />
        <Choice label="K 线周期" value={interval} options={[{ value: "1d", label: "日线" }, { value: "5m", label: "5 分钟" }]} onChange={(next) => setConfig(switchInterval(config, next))} />
        {custom && <>
          <StockInput value={config.symbol} onChange={(symbol) => update({ symbol, start_date: "" })} />
          <div className="train-choice"><label htmlFor="train-date">首个执行日</label>
            <DatePicker id="train-date" value={config.start_date ? dayjs(config.start_date) : null} onChange={(date) => update({ start_date: date?.format("YYYY-MM-DD") })}
              placeholder="留空随机选择" disabledDate={(date) => date.isAfter(dayjs(), "day") || [0, 6].includes(date.day())} />
          </div>
        </>}
        <Choice label="训练时长" value={days} options={durations[interval].map((value) => ({ value, label: value + " 天" }))} onChange={(days) => update({ days })} />
        <Choice label="初始资金" value={setup.initial_cash} options={[{ value: 100000, label: "10 万" }, { value: 1000000, label: "100 万" }]} onChange={(initial_cash) => update({ initial_cash })} />
        {minute && <Choice label="交易规则" value={setup.t_plus_one ? "t1" : "t0"} options={[{ value: "t1", label: "T+1" }, { value: "t0", label: "T+0" }]} onChange={(v) => update({ t_plus_one: v === "t1" })} />}
      </div>
      <p className="train-caption train-rules">
        {!custom && <span>结算前隐藏股票和日期</span>}
        <span>预览 {minute ? "96" : "60"} 根</span>
        <span>{days * (minute ? 48 : 1)} 次决策</span>
        <span>{setup.t_plus_one ? "下一交易日可卖" : "当日可卖"}</span>
      </p>
      <div className="train-row">
        <div role="status">
          {trainingAvailability(setup, custom ? single : coverage, selected)}
          {custom && selected?.start_date && <div className="train-muted">{selected.start_date} 至 {selected.end_date}</div>}
          {custom && isAdmin && symbol && <Button type="link" size="small" disabled={!!selected?.pending} loading={supplement.isPending} onClick={() => supplement.mutate({ symbol, interval })}>{selected?.pending ? "等待补采" : selected?.failed ? "重新补采" : "补采该股"}</Button>}
        </div>
        <Button type="primary" size="large" loading={busy} disabled={!samples || (custom && !symbol)} onClick={() => start(setup)}>开始训练</Button>
      </div>
    </section>
    <Library isAdmin={isAdmin} coverage={coverage} refresh={() => { coverage.refetch(); if (symbol) single.refetch(); }} />
  </div>;
}

function Decision({ session, busy, submit }) {
  const [target, setTarget] = useState(null);
  const [note, setNote] = useState("");
  const confirm = () => !busy && submit({ version: session.version, target, note });
  return <div className="train-trade">
    <h3>目标仓位</h3>
    <div className="train-targets" role="group" aria-label="选择目标仓位">
      {[null, 0, 0.25, 0.5, 0.75, 1].map((value) => <Button key={String(value)} aria-pressed={value === target} disabled={busy} onClick={() => setTarget(value)}>{decisionLabel(value)}</Button>)}
    </div>
    <Input.TextArea placeholder="记录这次判断的理由（选填）" aria-label="决策理由" disabled={busy} value={note} maxLength={500} autoSize={{ minRows: 2, maxRows: 4 }} onChange={(e) => setNote(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.repeat && !e.nativeEvent.isComposing) {
          e.preventDefault();
          confirm();
        }
      }} />
    <Button type="primary" block size="large" loading={busy} title="填写理由时按 Ctrl / ⌘ + Enter 提交"
      onClick={(e) => { if (e.detail <= 1) confirm(); }}>{target == null ? "保持并推进" : "确认调仓并推进"} · {session.interval === "1d" ? "下一日" : "下一根"}</Button>
    <div className="train-muted">下一根开盘模拟成交，计入滑点和费用。每步提交后不可撤回。</div>
    <div role="status">{session.events.at(-1)?.message}</div>
  </div>;
}

function Score({ account: a }) {
  return <div className="train-score">
    <div><span>总资产（元）</span><strong>{number(a.equity)}</strong></div>
    <div><span>我的收益</span><strong className={color(a.return_pct)}>{percent(a.return_pct)}</strong></div>
    <div><span>买入持有</span><strong className={color(a.benchmark_return_pct)}>{percent(a.benchmark_return_pct)}</strong></div>
    <div><span>超额收益</span><strong className={color(a.excess_pct)}>{percent(a.excess_pct)}</strong></div>
    <div><span>最大回撤</span><strong>{percent(a.max_drawdown_pct, false)}</strong></div>
    <div><span>交易费用（元）</span><strong>{number(a.total_fees)}</strong></div>
  </div>;
}

function TradeReview({ session, userId, onReview }) {
  const [expanded, setExpanded] = useState(false);
  const query = useQuery({
    queryKey: ["training", userId, "trade-review", session.id],
    queryFn: ({ signal }) => api.getTrainingReview(session.id, { signal }),
    enabled: expanded, staleTime: Infinity, retry: false,
  });
  return <section className="replay-panel train-block">
    <div className="train-row"><h2>调仓复盘</h2>
      <Button size="small" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? "收起比较" : "如果当时保持仓位"}
      </Button>
    </div>
    {expanded && <>
      <p className="train-muted">每次只把一笔已成交的调仓改为保持仓位，后续仍按原目标撮合至本局结束。按原操作相对保持仓位的期末资产差从低到高排列，各次差额不能相加。</p>
      {query.isPending && <Spin aria-label="正在复算调仓" />}
      {query.isError && <Alert type="warning" message={api.getApiErrorMessage(query.error)}
        action={<Button onClick={() => query.refetch()}>重试</Button>} />}
      {query.data && <ol className="train-events">{query.data.items.map(item => {
        const event = session.events[item.step - 1];
        return <li key={item.step}>
          <div className="train-row"><strong>第 {item.step} 步 · {event.label} · {decisionLabel(event.target)}</strong>
            <Button size="small" onClick={() => onReview(item.step)}>回看决策</Button>
          </div>
          <div>若保持仓位，期末资产为 {number(item.hold_equity)} 元。
            <strong className={color(item.difference)}>{Math.abs(item.difference) < 0.005 ? "两者基本持平" :
              "原操作" + (item.difference < 0 ? "少 " : "多 ") + number(Math.abs(item.difference)) + " 元"}</strong>
          </div>
          {event.note && <p>{event.note}</p>}
        </li>;
      })}</ol>}
    </>}
  </section>;
}

function Round({ session, userId, busy, submit, finish, start, leave }) {
  const [review, setReview] = useState(null);
  const chart = useRef(null);
  const active = session.status === "active";
  const a = reviewedAccount(session, review);
  const decision = review == null ? null : session.events[review];
  const reviewStep = step => { setReview(step - 1); chart.current?.scrollIntoView({ block: "start" }); };
  return <>
    <section className="replay-panel train-block">
      <div className="train-row">
        <h2>{sessionTitle(session)} <Tag>{active ? "练习中" : session.step < session.total_steps ? "提前结算" : "已结算"}</Tag></h2>
        <div className="train-actions">
          <Button disabled={busy} onClick={leave}>返回训练列表</Button>
          {active ? <Popconfirm title="提前结算本局？" description="按当前收盘价计算资产，结算后无法继续推进。" okText="结算" cancelText="取消" onConfirm={finish}><Button disabled={busy}>提前结算</Button></Popconfirm> :
            <><Button disabled={busy} onClick={() => start({ retry_id: session.id })}>重练本局</Button>
            <Button type="primary" disabled={busy} onClick={() => start(buildSetup({ ...session, mode: "blind" }))}>随机再来一局</Button></>}
        </div>
      </div>
      <div className="train-muted">{periodName(session.interval)} · {ruleName(session.t_plus_one)} · {session.days} 个交易日 · 已解锁 {session.step} / {session.total_steps} 根 {session.start_date && " · " + session.start_date}{session.end_date && " 至 " + session.end_date}{session.source && " · " + session.source}</div>
      <Score account={session.account} />
    </section>
    <div className="train-round">
      <div className="replay-panel train-block" ref={chart}>
        {decision && <div className="train-review">
          <div className="train-row">
            <strong>第 {decision.step} 步决策前 · {decisionLabel(decision.target)}</strong>
            <div className="train-actions">
              <Button size="small" disabled={review === 0} onClick={() => setReview(review - 1)}>上一步</Button>
              <Button size="small" disabled={review === session.events.length - 1} onClick={() => setReview(review + 1)}>下一步</Button>
              <Button size="small" onClick={() => setReview(null)}>返回完整行情</Button>
            </div>
          </div>
          {decision.note && <p>{decision.note}</p>}
        </div>}
        <TrainingChart session={session} userId={userId} reviewStep={review} />
      </div>
      <aside className="replay-panel train-block">
        <div className="train-row"><h2>{decision ? "决策前账户" : "模拟账户"}</h2><span>已成交 {a.trade_count} 笔</span></div>
        <dl className="train-position">
          <div><dt>当前仓位</dt><dd>{percent(a.weight == null ? null : a.weight * 100, false)}</dd></div>
          <div><dt>可用资金</dt><dd>{number(a.cash)}</dd></div>
          <div><dt>持有 / 可卖（股）</dt><dd>{number(a.shares, 0)} / {number(a.available, 0)}</dd></div>
          <div><dt>持仓均价</dt><dd>{a.shares ? number(a.avg_cost) : "—"}</dd></div>
        </dl>
        {active ? <Decision key={session.version} session={session} busy={busy} submit={submit} /> : decision ?
          <div className="train-outcome"><h3>{decision.label}</h3><p>{decision.message}</p><p>收盘后资产 {number(decision.account.equity)} 元</p></div> :
          <><p>初始资金 {number(session.initial_cash)} 元</p><p>买入持有期末资产 {number(a.benchmark_equity)} 元</p><p className="train-muted">最终资产按最后一根已解锁 K 线的收盘价计算。基准从首个执行日起尝试满仓买入，首次成交后持有至结算。</p></>}
      </aside>
    </div>
    <section className="replay-panel train-block"><h2>资产曲线</h2><EquityChart session={session} />
      <p className="train-caption">模拟交易使用不复权价，除权除息可能导致跳空。历史涨跌停和成交量限制按可得数据估算，结果仅供练习。</p>
    </section>
    {!active && session.account.trade_count > 0 && <TradeReview session={session} userId={userId} onReview={reviewStep} />}
    <section className="replay-panel train-block"><h2>交易与笔记</h2>
      {!session.events.length && <p className="train-muted">暂无记录，请先提交仓位决策。</p>}
      <ol className="train-events">{session.events.slice().reverse().map((event) => <li key={event.step}>
        <div className="train-row"><strong>第 {event.step} 步 · {event.label} · {decisionLabel(event.target)}</strong>
          {!active && <Button size="small" onClick={() => reviewStep(event.step)}>回看决策</Button>}
        </div>
        <div>{event.message}{event.trade && " · 费用 " + number(event.trade.fee) + " 元"} · 资产 {number(event.account.equity)} 元</div>
        {event.note && <p>{event.note}</p>}
      </li>)}</ol>
    </section>
  </>;
}

function History({ history, open }) {
  if (!history.isError && history.data?.items.length === 0 && !history.data.stats.length) return <p className="train-muted">暂无训练记录</p>;
  return <section className="replay-panel train-block">
    <h2>历史战绩</h2>
    {history.isPending && <Spin aria-label="读取历史战绩" />}
    {history.isError && <Alert type="error" message={api.getApiErrorMessage(history.error)} action={<Button onClick={() => history.refetch()}>重试</Button>} />}
    {history.data?.stats.length > 0 && <>
      {history.data.stats.map((s) => <div className="train-stat" key={[s.mode, s.interval, s.t_plus_one, s.is_retry, s.early_finish].join("-")}>
        <strong>{trainingMode(s.mode)} · {periodName(s.interval)} · {ruleName(s.t_plus_one)} · {s.is_retry ? "重练" : "首练"} · {s.early_finish ? "提前结束" : "完整"}</strong>
        <span>{s.count} 局</span><span>平均收益 {percent(s.avg_return_pct)}</span><span>跑赢持有 {percent(s.win_rate_pct, false)}</span><span>平均回撤 {percent(s.avg_drawdown_pct, false)}</span>
      </div>)}
      <p className="train-muted">首练和重练、完整练习和提前结算分别统计，未推进的对局除外。</p>
    </>}
    <ul className="train-history">{history.data?.items.map((s) => <li key={s.id}>
      <div><strong>{sessionTitle(s)} {s.is_retry && <Tag>重练</Tag>}</strong>
        <div className="train-muted">{s.status === "finished" && trainingMode(s.mode) + " · "}{periodName(s.interval)} · {ruleName(s.t_plus_one)} · {s.step}/{s.total_steps} 根 · {s.updated_at && dayjs(s.updated_at).isValid() ? dayjs(s.updated_at).format("YYYY-MM-DD HH:mm") : "—"}</div></div>
      <span className={color(s.account.return_pct)}>{percent(s.account.return_pct)}</span>
      <Button size="small" onClick={() => open(s.id)}>{s.status === "active" ? "继续训练" : "查看成绩"}</Button>
    </li>)}</ul>
  </section>;
}

export default function Training({ user }) {
  const [params, setParams] = useSearchParams();
  const client = useQueryClient();
  const { message } = App.useApp();
  const isAdmin = user?.role === "admin";
  const uid = user?.id;
  const key = ["training", uid];
  const id = params.get("session");
  const history = useQuery({ queryKey: [...key, "history"], queryFn: ({ signal }) => api.listTrainingSessions({ signal }), staleTime: 0, enabled: !id });
  const initialized = useRef(false);
  const coverage = useQuery({
    queryKey: [...key, "coverage", "all"],
    queryFn: async (context) => {
      if (isAdmin && !initialized.current) {
        const result = await api.enableTraining();
        initialized.current = true;
        return result;
      }
      return api.getTrainingCoverage(undefined, { signal: context.signal });
    },
    enabled: !id, staleTime: 0, refetchInterval: 15_000,
  });
  const details = useQuery({
    queryKey: [...key, "session", id], queryFn: ({ signal }) => api.getTrainingSession(id, { signal }),
    enabled: !!id, staleTime: 1_000, gcTime: 0,
  });
  const open = (session) => {
    setParams({ mode: "training", ...(session ? { session } : {}) }, { replace: true });
    window.scrollTo({ top: 0 });
  };
  const inFlight = useRef(false);
  const update = useMutation({
    mutationFn: ({ action, data, sessionId }) => action === "start" ? api.createTrainingSession(data) :
      action === "finish" ? api.finishTrainingSession(sessionId, data.version) : api.stepTrainingSession(sessionId, data),
    onSettled: () => { inFlight.current = false; },
  });
  const send = (action, data) => {
    if (inFlight.current) return;
    inFlight.current = true;
    update.mutate({ action, data, sessionId: id }, {
      onSuccess: (result) => {
        client.setQueryData([...key, "session", result.id], result);
        if (result.id !== id) open(result.id);
        if (result.status === "finished") window.scrollTo({ top: 0 });
      },
      onError: (err) => {
        message.error(api.getApiErrorMessage(err));
        if (err.response?.status === 409 && id) details.refetch();
      },
    });
  };
  const start = (data) => send("start", data);
  const leave = () => open();
  if (!id) return <div className="train">
    <Setup isAdmin={isAdmin} coverage={coverage} start={start} busy={update.isPending} userId={uid} />
    <History history={history} open={open} />
  </div>;
  if (details.isError) return <Alert type="error" message={api.getApiErrorMessage(details.error)}
    action={<div className="train-actions"><Button onClick={() => details.refetch()}>重试</Button><Button onClick={leave}>返回训练列表</Button></div>} />;
  if (!details.data) return <Spin aria-label="载入训练进度" />;
  return <div className="train">
    <Round key={id} session={details.data} userId={uid} busy={update.isPending || details.isFetching} start={start} leave={leave}
      submit={(data) => send("step", data)} finish={() => send("finish", { version: details.data.version })} />
  </div>;
}
