import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Button, Checkbox, Layout } from "antd";
import ArrowRightOutlined from "@ant-design/icons/es/icons/ArrowRightOutlined";
import ExportOutlined from "@ant-design/icons/es/icons/ExportOutlined";
import AppToolbar from "./AppToolbar.jsx";
import { ConfigConsoleButton } from "./ConfigConsole.jsx";
import { useAuth } from "./AuthContext.jsx";
import { LEARNING_RESOURCES, RESOURCE_REVIEWED_AT } from "./learningResources.js";
import { LEARNING_STEP_IDS, learningLevel, learningStorageKey, readLearningPreferences } from "./learningPreferences.js";
import "./LearningCenter.css";

const PATHS = {
  beginner: {
    title: "收支与投资基础",
    steps: [
      { id: "money", title: "整理收支", task: "列出本月收支和负债，标出近期必需支出。", resource: "actual-budget", action: "预算练习" },
      { id: "products", title: "比较股票与基金", task: "比较持有的资产，解释分散投资仍会亏损的原因。", resource: "sse-first-steps", action: "入市第一课" },
      { id: "reading", title: "读一本入门书", task: "记下新概念、疑问和待核实的事实。", resource: "financial-freedom", action: "入门书单" },
      { id: "observation", title: "记录公司业务", task: "对照公司资料和财报，记下主要业务、盈利来源、待核实的问题和原文出处。", to: "/", action: "关注个股" },
    ],
  },
  experienced: {
    title: "财报、研究与复盘",
    steps: [
      { id: "reports", title: "读一份财报", task: "核对三张财务报表的报告期、单位和审计意见，记录营收、净利润与经营现金流的差异及原文页码。", resource: "sse-annual-reports", action: "财报课程" },
      { id: "evidence", title: "建立研究档案", task: "记录问题、判断、支持证据和失效条件。", to: "/research", action: "研究档案" },
      { id: "review", title: "复盘一次判断", task: "逐日回放，找出判断失误时漏看的证据。", to: "/replay", action: "K 线复盘" },
    ],
  },
};

const CONCEPTS = [
  ["股票、基金、ETF 有什么区别？", "股票代表公司的一部分所有权；基金把投资者的资金集合起来，按约定的策略投资。ETF 是可在交易所买卖的基金，许多 ETF 跟踪指数。基金和 ETF 都可能亏损。"],
  ["复利是不是保证赚钱？", "复利是把收益留在本金中继续参与计算。例如每年都增长 5%，100 元两年变成 110.25 元；这是数学假设，投资回报会波动，也可能为负。"],
  ["回撤与涨跌幅有什么不同？", "回撤衡量从此前高点跌了多少。100 元跌到 80 元是 20% 回撤，但从 80 元回到 100 元需要上涨 25%。短期涨跌幅只比较选定区间的起点和终点。"],
  ["公司赚钱，为什么现金可能减少？", "收入、利润和实际收付现金的时间可能不同。例如确认销售收入后，客户还未付款。读财报时需要结合应收账款、经营现金流和利润，不能只看一个数字。"],
  ["历史回测好，未来就会好吗？", "回测是在历史数据上模拟规则。把未来信息带进过去、反复挑选最好的参数、遗漏手续费和无法成交的情况，都可能夸大结果。历史表现不能保证未来收益。"],
];

function ResourceCard({ resource }) {
  return <article className="learning-resource" id={`resource-${resource.id}`}>
    <div className="learning-resource__tags"><span>{resource.kind}</span><span>{resource.language}</span></div>
    <h3>{resource.title}</h3>
    <p>{resource.description}</p>
    <dl>
      <div><dt>适合谁</dt><dd>{resource.prerequisite}</dd></div>
      <div><dt>从哪开始</dt><dd>{resource.startWith}</dd></div>
      <div><dt>读后练习</dt><dd>{resource.exercise}</dd></div>
    </dl>
    <p className="learning-resource__caution">{resource.caution}</p>
    <div className="learning-resource__actions">
      <a href={resource.url} target="_blank" rel="noopener noreferrer">打开资料 <ExportOutlined /></a>
      {resource.practiceUrl ? <a href={resource.practiceUrl} target="_blank" rel="noopener noreferrer">打开演示 <ExportOutlined /></a> : null}
    </div>
    <details className="learning-source"><summary>来源与授权</summary><p>{resource.license}</p>
      {resource.repoUrl ? <a href={resource.repoUrl} target="_blank" rel="noopener noreferrer">GitHub 仓库 ↗</a> : null}
      {resource.licenseUrl ? <a href={resource.licenseUrl} target="_blank" rel="noopener noreferrer">查看授权说明 ↗</a> : null}
    </details>
  </article>;
}

export default function LearningCenter() {
  const { user } = useAuth();
  return <LearningWorkspace key={user?.id ?? "guest"} />;
}

function LearningWorkspace() {
  const { user, authRequired, logout } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const storageKey = learningStorageKey(user?.id);
  const [preferences, setPreferences] = useState(() => {
    try { return readLearningPreferences(window.localStorage, storageKey); }
    catch { return { level: "beginner", completed: [] }; }
  });
  const [saveFailed, setSaveFailed] = useState(false);
  const pathTitleRef = useRef(null);
  const focusPathAfterChange = useRef(false);
  const requestedLevel = learningLevel(searchParams.get("level"));
  const level = requestedLevel || preferences.level;
  const path = PATHS[level];
  const completed = LEARNING_STEP_IDS[level].filter((id) => preferences.completed.includes(id)).length;
  const resourceOrder = path.steps.map((step) => step.resource).filter(Boolean);
  const rank = (id) => resourceOrder.includes(id) ? resourceOrder.indexOf(id) : resourceOrder.length;
  const resources = LEARNING_RESOURCES.filter((resource) => resource.level === level)
    .sort((a, b) => rank(a.id) - rank(b.id));

  // Give the entry state an explicit URL so Back restores it after a level change.
  useEffect(() => {
    if (!requestedLevel) {
      setSearchParams((previous) => {
        const next = new URLSearchParams(previous);
        next.set("level", preferences.level);
        return next;
      }, { replace: true });
    }
  }, [requestedLevel, preferences.level, setSearchParams]);

  useEffect(() => {
    if (focusPathAfterChange.current) {
      focusPathAfterChange.current = false;
      pathTitleRef.current?.focus({ preventScroll: true });
      pathTitleRef.current?.scrollIntoView({ block: "start" });
    }
  }, [level]);

  function save(next) {
    setPreferences(next);
    try { window.localStorage.setItem(storageKey, JSON.stringify(next)); setSaveFailed(false); }
    catch { setSaveFailed(true); }
  }

  function chooseLevel(nextLevel) {
    save({ ...preferences, level: nextLevel });
    setSearchParams((previous) => { const next = new URLSearchParams(previous); next.set("level", nextLevel); return next; });
  }

  function toggleStep(id, checked) {
    save({ level, completed: checked ? [...new Set([...preferences.completed, id])] : preferences.completed.filter((item) => item !== id) });
  }

  return <Layout className="sva-layout learning-page">
    <AppToolbar active="learn" user={user} authRequired={authRequired} onLogout={logout} settingsAction={<ConfigConsoleButton isAdmin={user?.role === "admin"} />} />
    <main className="learning-main">
      <header className="learning-heading">
        <h1>学习入门</h1>
        <div className="learning-levels" role="group" aria-label="选择学习基础">
          <button type="button" aria-pressed={level === "beginner"} onClick={() => chooseLevel("beginner")}>零基础</button>
          <button type="button" aria-pressed={level === "experienced"} onClick={() => chooseLevel("experienced")}>有基础</button>
        </div>
      </header>
      <section className="learning-path" aria-labelledby="learning-path-title">
        <div className="learning-section-heading">
          <h2 id="learning-path-title" ref={pathTitleRef} tabIndex={-1}>{path.title}</h2>
          <span className="learning-progress" aria-live="polite">已完成 {completed} / {path.steps.length}</span>
        </div>
        <ol className="learning-steps">{path.steps.map((step) => <li key={step.id} className={preferences.completed.includes(step.id) ? "is-completed" : ""}>
          <h3><Checkbox aria-label={`已完成：${step.title}`} checked={preferences.completed.includes(step.id)} onChange={(event) => toggleStep(step.id, event.target.checked)}>{step.title}</Checkbox></h3>
          {step.to ? <Link to={step.to}>{step.action} <ArrowRightOutlined /></Link> : <a href={`#resource-${step.resource}`}>{step.action} <ArrowRightOutlined /></a>}
          <p>{step.task}</p>
        </li>)}</ol>
        <p className="learning-storage-note" role="status">{saveFailed ? "进度保存失败，离开本页后将丢失。" : "进度仅保存在当前浏览器。"}</p>
      </section>

      <section className="learning-library" aria-labelledby="learning-library-title">
        <div className="learning-section-heading">
          <h2 id="learning-library-title">{level === "beginner" ? "入门资料" : "进阶资料"}</h2>
          <span className="learning-review-date">核对日期 {RESOURCE_REVIEWED_AT}</span>
        </div>
        <div className="learning-resources">{resources.map((resource) => <ResourceCard key={resource.id} resource={resource} />)}</div>
      </section>

      {level === "beginner" ? <section className="learning-concepts" aria-labelledby="learning-concepts-title"><h2 id="learning-concepts-title">常见问题</h2>{CONCEPTS.map(([title, text]) => <details key={title}><summary>{title}</summary><p>{text}</p></details>)}
        <div className="learning-next"><Button onClick={() => { focusPathAfterChange.current = true; chooseLevel("experienced"); }}>学习财报与复盘 <ArrowRightOutlined /></Button></div>
      </section> : <div className="learning-next"><Link to="/monitor">管理观察计划 <ArrowRightOutlined /></Link></div>}
      <footer className="learning-footer">资料仅供学习，不构成收益承诺。交易规则以交易所最新公告为准。</footer>
    </main>
  </Layout>;
}
