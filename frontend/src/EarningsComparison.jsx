import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Alert, App, Button, Checkbox, Collapse, Input, Modal, Select, Spin, Table, Tag } from "antd";
import * as api from "./api.js";
import { DEEP_STAGES, DOCUMENT_STATUS, PERIOD_TYPES, earningsError, earningsKey, metricLabel, pdfPageUrl, sameStockDossiers, stageTokens } from "./earningsViewModel.js";
import { investmentKey, investmentUrl } from "./investmentViewModel.js";

function Excerpt({ row, paper }) {
  const url = pdfPageUrl(paper?.pdf_url, row.page);
  return <details className="earnings-excerpt">
    <summary>{row.period} · 第 {row.page} 页{row.table ? " · 含表格" : ""}{row.section ? " · " + row.section : ""}</summary>
    <blockquote>{row.quote}</blockquote>
    <p className="earnings-note">{row.parser} · 文件 {paper?.document_sha?.slice(0, 12)} {url && <a target="_blank" rel="noopener noreferrer" href={url}>打开 PDF 此页 ↗</a>}</p>
  </details>;
}

function ImportDialog({ userId, paper, selection, onClose }) {
  const [value, setValue] = useState(null);
  const [created, setCreated] = useState(null);
  const qc = useQueryClient();
  const query = useQuery({ queryKey: investmentKey(userId, "filing", paper.symbol), queryFn: ({ signal }) => api.getInvestmentOverview({ symbol: paper.symbol }, { signal }), retry: false });
  const targets = sameStockDossiers(query.data?.dossiers, paper.symbol);
  const chosen = value || created?.id || targets[0]?.id || "new";
  const save = useMutation({
    mutationFn: async () => {
      let id = chosen;
      if (id === "new") {
        const dossier = await api.createInvestmentDossier({
          title: (paper.symbol + " 财报跟踪").slice(0, 120), target_type: "stock", target_code: paper.symbol,
          objective: "对照历期正式财报，核实经营变化、风险与承诺履行。",
        });
        setCreated(dossier);
        setValue(dossier.id);
        id = dossier.id;
      }
      await api.importInvestmentFiling(id, { report_id: paper.id, extraction_id: paper.extraction_id, ...selection });
      return id;
    },
    retry: false,
    onSuccess: () => qc.invalidateQueries({ queryKey: investmentKey(userId) }),
  });
  const entries = created && !targets.some((d) => d.id === created.id) ? [...targets, created] : targets;
  return <Modal open title="加入个股研究" onCancel={onClose} cancelText="关闭" okText="加入档案" onOk={() => save.mutate()}
    confirmLoading={save.isPending} okButtonProps={{ disabled: !query.data || save.isSuccess }} maskClosable={!save.isPending}>
    <p>{paper.title} · {paper.report_period} · 文件 {paper.document_sha?.slice(0, 12)}</p>
    {save.isSuccess ? <Link to={investmentUrl(save.data)}>已加入档案，查看研究 ↗</Link> : <>
      <p>{selection.comparison_anchor_id ? "保存本期可核对指标和对应原文" : "保存所选 " + selection.excerpt_ids.length + " 段原文"}，不发起模型请求。</p>
      <Select aria-label="选择同股研究档案" style={{ width: "100%" }} value={chosen} onChange={setValue} loading={query.isPending}
        options={[...entries.map((d) => ({ value: d.id, label: d.title })), { value: "new", label: "新建 " + paper.symbol + " 财报跟踪档案" }]} />
    </>}
    {(save.error || query.error) && <Alert type="warning" message={earningsError(save.error || query.error)} />}
  </Modal>;
}

function Search({ report, userId, onImport }) {
  const [q, setQuery] = useState("");
  const [ids, setIds] = useState([]);
  const search = useQuery({
    queryKey: earningsKey(userId, report.symbol, "excerpts", report.id, report.extraction_id, q),
    queryFn: ({ signal }) => api.getEarningsExcerpts(report.id, q, { signal }), retry: false,
  });
  const items = search.data?.items || [];
  return <div className="earnings-search">
    <Input.Search aria-label="搜索财报原文" placeholder="输入问题或关键词，例如经销商库存变化" maxLength={200}
      onSearch={(value) => { setIds([]); setQuery(value.trim()); }} enterButton="查找原文" />
    {search.isPending ? <Spin /> : search.error ? <Alert type="warning" message={earningsError(search.error)} /> : <>
      <div className="earnings-document-actions">
        <span>显示{q ? "相关" : "开头"}片段 {items.length} 条，最多 16 条</span>
        <Button disabled={!ids.length} onClick={() => onImport(search.data.document, { excerpt_ids: ids })}>加入研究（{ids.length}）</Button>
      </div>
      {items.map((item) => <div className="earnings-check" key={item.id}>
        <Checkbox aria-label={"选择第 " + item.page + " 页片段"} checked={ids.includes(item.id)}
          onChange={(event) => setIds(event.target.checked ? [...ids, item.id] : ids.filter((id) => id !== item.id))} />
        <Excerpt row={item} paper={search.data.document} />
      </div>)}
    </>}
  </div>;
}

export function EarningsComparison({ report, userId, busy, workerEnabled, revision, onChanged }) {
  const { message } = App.useApp();
  const [action, setAction] = useState(null);
  const [open, setOpen] = useState(false);
  const query = useQuery({
    queryKey: earningsKey(userId, report.symbol, "comparison", report.id, revision),
    queryFn: ({ signal }) => api.getEarningsComparison(report.id, { signal }), enabled: open && !busy, retry: false,
  });
  const prepare = useMutation({
    mutationFn: () => api.prepareEarningsComparison(report.id), retry: false,
    onSuccess: async () => { await onChanged(); message.success("已提交跨期解析任务。"); },
  });
  const documents = query.data?.documents || [];
  const onImport = (paper, selection) => setAction({ paper, selection });
  const columns = [
    { title: "指标", dataIndex: "name", width: 118, render: (name, row) => <>{name}{row.basis_mismatch && <Tag color="orange">口径不同</Tag>}</> },
    ...documents.map((paper, index) => ({
      key: paper.id, width: 185,
      title: <>{paper.report_period}{paper.is_revision && <Tag>修订版</Tag>}
        <div className="earnings-note">{DOCUMENT_STATUS[paper.status] || paper.status} · {paper.announcement_date}</div>
        {query.data.rows.some((row) => row.cells[index]) &&
          <Button size="small" onClick={() => onImport(paper, { comparison_anchor_id: report.id })}>指标与原文加入研究</Button>}
      </>,
      render: (_, row) => {
        const metric = row.cells[index];
        return metric ? <><strong>{metricLabel(metric)}</strong><div className="earnings-note">{PERIOD_TYPES[metric.period_type]}</div>
          {metric.evidence.map((ref) => <Excerpt key={ref.id} row={ref} paper={paper} />)}</> : "—";
      },
    })),
  ];
  return <section className="earnings-compare">
    <Button size="small" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? "收起对照" : "查看近三期对照与原文"}</Button>
    {open && <>
      <div className="earnings-document-actions">
        <Button disabled={busy || !workerEnabled} loading={prepare.isPending} onClick={() => prepare.mutate()}>下载并解析同期财报</Button>
        <span>从所选版本向前取最多三期同类正式财报，此步骤不调用大模型。</span>
      </div>
      {(prepare.error || query.error) && <Alert type="warning" message={earningsError(prepare.error || query.error)} />}
      {busy || query.isFetching ? <Spin /> : query.data && <>
        <Table className="earnings-comparison-table" size="small" columns={columns} rowKey="name" dataSource={query.data.rows} pagination={false} scroll={{ x: 118 + 185 * documents.length }} />
        <p className="earnings-note">本地目录有 {documents.length} 期。仅显示可核对的原文数值和本账户解读中的指标。缺失或口径不清处留空，不做折算。请核对原始表格的期间和单位。</p>
        {documents[0]?.extraction_id && <Collapse ghost items={[{ key: "original", label: "查找本期原文并加入研究", children:
          <Search key={documents[0].extraction_id} userId={userId} report={documents[0]} onImport={onImport} /> }]} />}
      </>}
    </>}
    {action && <ImportDialog userId={userId} {...action} onClose={() => setAction(null)} />}
  </section>;
}

export function DeepInterpretation({ analysis, userId }) {
  const { documents, stages, metrics, evidence, model } = analysis.result;
  const [action, setAction] = useState(null);
  return <section className="earnings-interpretation">
    <div className="earnings-meta"><Tag color="blue">跨期深度解读</Tag><Tag>模型推断</Tag>{model} · {stages.length} 次请求</div>
    <p className="earnings-note">本次仅选取 {Object.keys(evidence).length} 段原文。请核对引用页、表格口径与 OCR 数字。引用可追溯到原页，仍需独立核实经营原因、风险是否新增和承诺履行情况。</p>
    {documents.map((d) => <div key={d.id} className="earnings-meta">{d.report_period} · {d.title} · {d.announcement_date} · {d.document_sha?.slice(0, 12) || "未下载"} · {d.parser_version || "未解析"}</div>)}
    <Collapse className="earnings-sections" ghost defaultActiveKey={["synthesis"]} items={[...stages].reverse().map((s) => ({
      key: s.stage, label: DEEP_STAGES[s.stage] + " · " + stageTokens(s.usage),
      children: <div className="earnings-findings">{s.findings.map((f, index) => <article key={index}>
        <Tag color={f.gap ? "orange" : "default"}>{f.topic}{f.gap ? " · 缺口" : ""}</Tag><p>{f.text}</p>
        {f.evidence_ids.map((key) => {
          const row = evidence[key];
          const paper = documents.find((d) => d.id === row.report_id);
          return <div key={key} className="earnings-check"><Excerpt row={row} paper={paper} />
            <Button size="small" onClick={() => setAction({ paper, selection: { excerpt_ids: [row.id] } })}>原文加入研究</Button></div>;
        })}
      </article>)}</div>,
    }))} />
    {metrics.length > 0 && <details><summary>本次引用指标（{metrics.length}）</summary>{metrics.map((metric) =>
      <div key={metric.report_id + metric.name} className="earnings-coverage">
        {metric.period} · {metric.name} · {metricLabel(metric)} · {PERIOD_TYPES[metric.period_type]}
        {metric.evidence.map((ref) => <Excerpt key={ref.id} row={ref} paper={documents.find((d) => d.id === ref.report_id)} />)}
      </div>)}</details>}
    {action && <ImportDialog userId={userId} {...action} onClose={() => setAction(null)} />}
  </section>;
}
