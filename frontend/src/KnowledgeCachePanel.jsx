import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App as AntApp, Button, Collapse, Drawer, Form, Input, Progress, Select, Space, Spin, Table, Tabs, Tag, Typography } from "antd";
import HistoryOutlined from "@ant-design/icons/es/icons/HistoryOutlined";
import { dataTime, formatDataSize } from "./dataCenterViewModel.js";
import { KNOWLEDGE_KINDS, knowledgeContent, knowledgeKey, knowledgeKind, knowledgeParams, knowledgeSource, knowledgeTask, promptPayload, shortRevision } from "./knowledgeCacheViewModel.js";
import * as api from "./api.js";
import QualityReview from "./QualityReview.jsx";
import "./KnowledgeCachePanel.css";

const { Title, Paragraph, Text } = Typography;
const EMPTY = [];
const scopes = [{ value: "all", label: "全部知识缓存" }, { value: "stocks", label: "个股特征缓存" }, { value: "relevance", label: "新闻相关性知识库" }, { value: "prompts", label: "提示词缓存" }];
const eventNames = { created: "建立版本", updated: "更新版本", unchanged: "检查无变化", activated: "启用历史版本", reset: "恢复默认", repaired: "修复本地副本", projection_repaired: "修复本地副本", integrity_error: "完整性检查异常", prompt_updated: "修改提示词", prompt_reset: "恢复默认", prompt_activated: "启用历史版本" };
const numberText = (value) => Number.isFinite(value) ? value.toLocaleString("zh-CN") : "—";
const listItems = (data) => Array.isArray(data) ? data : data?.items || EMPTY;
const promptText = (document) => typeof document?.content?.text === "string" ? document.content.text : knowledgeContent(document?.content);
const mutationError = (error) => error?.isAxiosError || error?.response ? api.getApiErrorMessage(error) : error?.message || "请检查输入后重试。";

function QueryError({ query, title }) {
  return query.isError ? <Alert className="knowledge-banner" type="warning" showIcon message={title} description={api.getApiErrorMessage(query.error)} action={<Button size="small" loading={query.isFetching} onClick={() => void query.refetch()}>重试</Button>} /> : null;
}

function Metadata({ metadata }) {
  return <dl className="knowledge-metadata"><div><dt>类别</dt><dd>{knowledgeKind(metadata.kind)}</dd></div><div><dt>版本</dt><dd><Text copyable>{metadata.revision_id}</Text></dd></div><div><dt>更新时间（北京）</dt><dd>{dataTime(metadata.updated_at || metadata.created_at)}</dd></div><div><dt>来源</dt><dd>{knowledgeSource(metadata)}</dd></div><div><dt>本地文件</dt><dd><Text copyable={metadata.current_path ? { text: metadata.current_path } : false}>{metadata.current_path || "—"}</Text></dd></div><div><dt>修改原因</dt><dd>{metadata.reason || "未填写"}</dd></div></dl>;
}

function Events({ userId, kind, documentKey, compact = false }) {
  const params = useMemo(() => ({ ...(kind ? { kind } : {}), ...(documentKey ? { key: documentKey } : {}), limit: compact ? 12 : 30 }), [kind, documentKey, compact]);
  const query = useQuery({ queryKey: knowledgeKey(userId, "events", params), queryFn: ({ signal }) => api.getKnowledgeEvents(params, { signal }), staleTime: 15_000, refetchOnWindowFocus: false });
  return <><QueryError query={query} title="更新记录读取失败" /><Table className="knowledge-events" size="small" rowKey="event_id" dataSource={listItems(query.data)} loading={query.isLoading} scroll={{ x: 670 }} pagination={{ pageSize: compact ? 6 : 10, hideOnSinglePage: true, showSizeChanger: false }} locale={{ emptyText: query.isError || query.isLoading ? null : "暂无更新记录" }} columns={[
    { title: "时间（北京）", width: 130, render: (_, item) => dataTime(item.created_at) },
    ...(!documentKey ? [{ title: "文档", width: 180, render: (_, item) => <div>{item.key}<small className="knowledge-subtext">{knowledgeKind(item.kind)}</small></div> }] : []),
    { title: "动作", width: 130, render: (_, item) => eventNames[item.event_type] || item.event_type || "检查" },
    { title: "原因 / 版本", render: (_, item) => <div>{item.reason || "—"}<small className="knowledge-subtext">{shortRevision(item.revision_id)}{item.actor_id ? ` · 操作者 ${item.actor_id}` : ""}</small></div> },
  ]} /></>;
}

function PromptEditor({ document, definition, onChanged }) {
  const [content, setContent] = useState(promptText(document));
  const [reason, setReason] = useState("");
  const { message } = AntApp.useApp();
  const mutation = useMutation({ mutationFn: (action) => {
    const payload = promptPayload(action === "save" ? content : undefined, reason, document.metadata.revision_id);
    return action === "reset" ? api.resetKnowledgePrompt(document.metadata.key, payload) : api.updateKnowledgePrompt(document.metadata.key, payload);
  }, retry: false, onSuccess: async () => { await onChanged(); message.success("提示词已保存并启用。"); } });
  const placeholders = definition?.required_placeholders || definition?.required_variables || EMPTY;
  return <div className="knowledge-editor">
    <Paragraph className="data-caption">仅影响后续分析。{definition?.description || ""}</Paragraph>
    {placeholders.length ? <Paragraph className="data-caption">需保留变量：{placeholders.map((item) => <Text code key={item}>{item}</Text>)}</Paragraph> : null}
    <Form layout="vertical" onFinish={() => mutation.mutate("save")}>
      <Form.Item label="提示词内容"><Input.TextArea aria-label="提示词内容" disabled={mutation.isPending} value={content} onChange={(event) => setContent(event.target.value)} rows={17} maxLength={20000} showCount spellCheck={false} className="knowledge-prompt-input" /></Form.Item>
      <Form.Item label="变更原因（写入版本记录）" required><Input aria-label="提示词变更原因" disabled={mutation.isPending} value={reason} onChange={(event) => setReason(event.target.value)} maxLength={400} /></Form.Item>
      {mutation.isError ? <Alert className="knowledge-banner" type="error" showIcon message="提示词未保存" description={mutation.error?.response?.status === 409 ? "当前版本已变更。请先复制草稿，再重新打开文档核对。" : mutationError(mutation.error)} /> : null}
      <Space wrap><Button type="primary" htmlType="submit" aria-label="保存并启用" loading={mutation.isPending} disabled={content === promptText(document)}>保存并启用</Button><Button disabled={mutation.isPending} onClick={() => mutation.mutate("reset")}>恢复默认</Button></Space>
    </Form>
  </div>;
}

function History({ userId, item, current, onChanged, editable }) {
  const [revision, setRevision] = useState();
  const [reason, setReason] = useState("");
  const [page, setPage] = useState(1);
  const { message } = AntApp.useApp();
  const params = useMemo(() => ({ kind: item.kind, key: item.key, offset: (page - 1) * 8, limit: 8 }), [item.kind, item.key, page]);
  const query = useQuery({ queryKey: knowledgeKey(userId, "history", params), queryFn: ({ signal }) => api.getKnowledgeHistory(params, { signal }), placeholderData: (previous) => previous, refetchOnWindowFocus: false });
  const selected = useQuery({ queryKey: knowledgeKey(userId, "revision", { kind: item.kind, key: item.key, revision }), queryFn: ({ signal }) => api.getKnowledgeDocument({ kind: item.kind, key: item.key, revision_id: revision }, { signal }), enabled: Boolean(revision), staleTime: Infinity, refetchOnWindowFocus: false });
  const activate = useMutation({ mutationFn: () => api.activateKnowledgePrompt(item.key, { ...promptPayload(undefined, reason, current?.metadata?.revision_id), revision_id: revision }), retry: false, onSuccess: async () => { await onChanged(); setReason(""); message.success("已启用历史版本。"); } });
  const active = current?.metadata?.revision_id;
  return <><QueryError query={query} title="版本记录读取失败" /><Table className="knowledge-history" locale={{ emptyText: query.isLoading || query.isError ? null : "暂无历史版本" }} size="small" rowKey="revision_id" dataSource={listItems(query.data)} loading={query.isLoading || query.isFetching} scroll={{ x: 600 }} pagination={{ current: page, pageSize: 8, total: query.data?.total || 0, hideOnSinglePage: true, showSizeChanger: false, showQuickJumper: true, showTotal: (total) => `共 ${total.toLocaleString("zh-CN")} 个版本`, onChange: (next) => { setPage(next); setRevision(undefined); setReason(""); activate.reset(); } }} columns={[
    { title: "版本 / 创建时间", width: 165, render: (_, version) => <div><Text code>{shortRevision(version.revision_id)}</Text>{version.revision_id === active ? <Tag color="blue">当前启用</Tag> : null}<small className="knowledge-subtext">{dataTime(version.created_at)}</small></div> },
    { title: "原因", render: (_, version) => version.reason || "—" },
    { title: "操作", width: 120, render: (_, version) => <Button size="small" type={revision === version.revision_id ? "link" : "default"} onClick={() => { setRevision(version.revision_id); activate.reset(); }}>内容与差异</Button> },
  ]} />{revision ? <section className="knowledge-version-detail"><QueryError query={selected} title="历史版本读取失败" />{selected.isPending ? <Spin /> : selected.data ? <><Title level={5}>历史版本 {shortRevision(revision)}</Title><Metadata metadata={selected.data.metadata} /><Collapse ghost items={[{ key: "content", label: "版本全文", children: <pre className="knowledge-content">{knowledgeContent(selected.data.content)}</pre> }]} /><Title level={5}>与上一版的差异</Title>{selected.data.diff?.text ? <><pre className="knowledge-diff">{selected.data.diff.text}</pre>{selected.data.diff.truncated ? <Paragraph className="data-caption">差异过长，请核对版本全文。</Paragraph> : null}</> : <Paragraph className="data-caption">{selected.data.diff?.from_revision ? "内容未变。" : "没有可比较的上一版。"}</Paragraph>}{editable && revision !== active ? <div className="knowledge-activate"><label htmlFor="knowledge-activate-reason">启用原因</label><Input id="knowledge-activate-reason" disabled={activate.isPending} value={reason} maxLength={400} onChange={(event) => setReason(event.target.value)} /><Button aria-label="启用此历史版本" icon={<HistoryOutlined aria-hidden="true" />} loading={activate.isPending} onClick={() => activate.mutate()}>启用此历史版本</Button>{activate.error ? <Alert type="error" showIcon message="历史版本未启用" description={mutationError(activate.error)} /> : null}</div> : null}</> : null}</section> : null}</>;
}

function documentTitle(item, definitions) {
  if (item.kind === "prompts") {
    if (item.key === "migration.legacy") return "旧版提示词迁移记录";
    const key = item.key?.replace(/^default\./, "");
    const definition = definitions.find((entry) => (entry.name || entry.key) === key);
    const label = definition?.title || definition?.label;
    if (label) return key === item.key ? label : `${label}（内置默认）`;
  }
  return item.provenance?.title || item.provenance?.name || item.key;
}

function DocumentDrawer({ item, userId, definitions, onClose, onChanged }) {
  const [tab, setTab] = useState("content");
  const params = useMemo(() => ({ kind: item.kind, key: item.key }), [item.kind, item.key]);
  const query = useQuery({ queryKey: knowledgeKey(userId, "document", params), queryFn: ({ signal }) => api.getKnowledgeDocument(params, { signal }), staleTime: 0, refetchOnWindowFocus: false });
  const definition = definitions.find((entry) => (entry.name || entry.key) === item.key);
  const editable = item.kind === "prompts" && Boolean(definition);
  return <Drawer open title={documentTitle(item, definitions)} width={900} onClose={onClose} destroyOnHidden rootClassName="knowledge-drawer"><QueryError query={query} title="知识文档读取失败" />{query.isPending ? <div className="data-loading"><Spin /></div> : query.data ? <><Metadata metadata={query.data.metadata} /><Tabs activeKey={tab} onChange={setTab} destroyOnHidden items={[
    { key: "content", label: editable ? "编辑提示词" : "当前内容", children: editable ? <PromptEditor key={query.data.metadata.revision_id} document={query.data} definition={definition} onChanged={onChanged} /> : <><Paragraph className="data-caption">只读。更新内容请重建对应类别。</Paragraph><pre className="knowledge-content">{knowledgeContent(query.data.content) || "暂无内容，请先重建对应类别。"}</pre></> },
    { key: "history", label: "版本与差异", children: <History userId={userId} item={item} current={query.data} onChanged={onChanged} editable={editable} /> },
    { key: "events", label: "更新记录", children: <Events userId={userId} kind={item.kind} documentKey={item.key} /> },
  ]} /></> : null}</Drawer>;
}

export default function KnowledgeCachePanel({ userId }) {
  const queryClient = useQueryClient();
  const { message } = AntApp.useApp();
  const [filters, setFilters] = useState({ page: 1, pageSize: 20 });
  const [scope, setScope] = useState("all");
  const [selected, setSelected] = useState(null);
  const completedTask = useRef("");
  const params = useMemo(() => knowledgeParams(filters), [filters]);
  const overview = useQuery({ queryKey: knowledgeKey(userId, "overview"), queryFn: ({ signal }) => api.getKnowledgeOverview({ signal }), staleTime: 15_000, refetchOnWindowFocus: false });
  const documents = useQuery({ queryKey: knowledgeKey(userId, "documents", params), queryFn: ({ signal }) => api.getKnowledgeDocuments(params, { signal }), staleTime: 15_000, refetchOnWindowFocus: false });
  const prompts = useQuery({ queryKey: knowledgeKey(userId, "prompts"), queryFn: ({ signal }) => api.getKnowledgePrompts({ signal }), staleTime: 30_000, refetchOnWindowFocus: false });
  const status = useQuery({ queryKey: knowledgeKey(userId, "status"), queryFn: ({ signal }) => api.getKnowledgeStatus({ signal }), refetchInterval: (query) => knowledgeTask(query.state.data)?.running ? 2000 : 15000, refetchIntervalInBackground: false, refetchOnWindowFocus: false });
  const task = knowledgeTask(status.data);
  const taskStamp = task && !task.running ? `${task.id}:${task.status}:${task.finished_at}` : "";
  useEffect(() => {
    if (!taskStamp || completedTask.current === taskStamp) return;
    completedTask.current = taskStamp;
    for (const section of ["overview", "documents", "prompts", "document", "history", "events"]) void queryClient.invalidateQueries({ queryKey: knowledgeKey(userId, section) });
  }, [taskStamp, queryClient, userId]);
  const refresh = () => queryClient.invalidateQueries({ queryKey: knowledgeKey(userId) });
  const rebuild = useMutation({ mutationFn: () => api.rebuildKnowledge({ scope }), retry: false, onSuccess: (result) => {
    queryClient.setQueryData(knowledgeKey(userId, "status"), (current) => ({ ...current, worker_enabled: result.worker_enabled, active_job: result.job }));
    message.info(result.deduplicated ? "已有重建任务。" : "重建任务已提交。");
    void status.refetch();
  } });
  const setFilter = (key, value) => setFilters((current) => ({ ...current, [key]: value, page: 1 }));
  const definitions = listItems(prompts.data);
  return <div className="knowledge-cache-panel">
    <QueryError query={overview} title="知识缓存目录读取失败" />
    <div className="knowledge-rebuild">
      <div>
        <Title level={5}>重建知识缓存</Title>
        <p>使用本地资料，保留自定义提示词。</p>
      </div>
      <Space wrap>
        <Select aria-label="知识重建范围" value={scope} options={scopes} onChange={setScope} />
        <Button aria-label="重建所选缓存" onClick={() => rebuild.mutate()} loading={rebuild.isPending} disabled={task?.running}>重建</Button>
      </Space>
    </div>
    {status.data?.worker_enabled === false ? <Alert className="knowledge-banner" type="info" showIcon message="后台重建服务未启用" description="提交的任务会等待服务启用后处理。" /> : null}
    {status.data ? <Paragraph className="data-caption">{status.data.auto_sync_enabled === false ? "自动同步已暂停" : status.data.next_sync_at ? `下次同步 ${dataTime(status.data.next_sync_at)}（北京）` : "后台同步计划待确认"}</Paragraph> : null}
    <QueryError query={status} title="重建任务状态读取失败" />{rebuild.isError ? <Alert className="knowledge-banner" type="error" showIcon message="重建任务未提交" description={api.getApiErrorMessage(rebuild.error)} /> : null}
    {task ? <div className="knowledge-banner" role="status">
      <Text type={task.type === "error" ? "danger" : task.type === "warning" ? "warning" : "secondary"}>
        {task.label}{task.progressText ? ` · ${task.progressText}` : ""}{task.failed ? ` · ${task.failed} 项失败` : ""}
      </Text>
      {task.running && task.percent !== null ? <Progress percent={task.percent} size="small" /> : null}
      {task.type === "error" || task.type === "warning" ? <p className="data-caption">请核对更新记录后重试。</p> : null}
    </div> : null}
    <Collapse className="knowledge-banner" items={[{key:"evaluation", label:"AI 研究质量中心 · 提示词与模型评测", children:<QualityReview userId={userId} definition={definitions.find(d => d.name === "news_relevance")} />}]} />
    {definitions.length ? <details className="knowledge-prompt-shortcuts">
      <summary>当前提示词（{definitions.length}）</summary>
      {definitions.map((definition) => <article key={definition.name || definition.key}>
        <div>
          <strong>{definition.title || definition.label || definition.name || definition.key}</strong>
          <small>{definition.overridden ? "自定义" : "内置默认"}</small>
        </div>
        <Button size="small" onClick={() => setSelected({ kind: "prompts", key: definition.name || definition.key })}>编辑与版本</Button>
      </article>)}
    </details> : null}
    <div className="knowledge-filters">
      <div className="knowledge-summary" role="group" aria-label="知识类别筛选">
        <button type="button" aria-pressed={!filters.kind} onClick={() => setFilter("kind", undefined)}>全部</button>
        {KNOWLEDGE_KINDS.map((kind) => {
          const counts = overview.data?.kinds?.[kind.value];
          return <button type="button" key={kind.value} aria-pressed={filters.kind === kind.value} onClick={() => setFilter("kind", kind.value)}>
            {kind.label}
            {counts ? <small>{counts.documents === 0 && counts.revisions === 0 ? "暂无文档" : `${numberText(counts.documents)} 份 · ${numberText(counts.revisions)} 个版本`}</small> : null}
          </button>;
        })}
      </div>
      <Input.Search aria-label="搜索知识文档" placeholder="股票代码、名称或文档标识" maxLength={128} allowClear onSearch={(value) => setFilter("q", value)} enterButton />
    </div>
    <QueryError query={documents} title="知识文档列表读取失败" /><QueryError query={prompts} title="提示词定义读取失败" />
    <Table className="knowledge-documents" size="small" rowKey={(item) => `${item.kind}:${item.key}`} dataSource={listItems(documents.data)} loading={documents.isLoading || documents.isFetching} scroll={{ x: 900 }} pagination={{ current: filters.page, pageSize: filters.pageSize, total: documents.data?.total || 0, showSizeChanger: true, pageSizeOptions: [20, 50, 100], showTotal: (total) => `共 ${total.toLocaleString("zh-CN")} 份文档`, onChange: (page, pageSize) => setFilters((current) => ({ ...current, page: pageSize === current.pageSize ? page : 1, pageSize })) }} locale={{ emptyText: documents.isLoading || documents.isError ? null : (params.kind || params.q) ? "没有匹配文档，请调整筛选条件" : "暂无文档，请先重建知识缓存" }} columns={[
      { title: "文档", width: 240, render: (_, item) => {
        const title = documentTitle(item, definitions);
        return <div className="knowledge-document-title"><strong>{title}</strong>{title !== item.key ? <small>{item.key}</small> : null}</div>;
      } },
      { title: "类别 / 来源", width: 195, render: (_, item) => <div>{knowledgeKind(item.kind)}<small className="knowledge-subtext">{knowledgeSource(item)}</small></div> },
      { title: "当前版本", width: 145, render: (_, item) => <div><Text code>{shortRevision(item.revision_id)}</Text><small className="knowledge-subtext">{formatDataSize(item.byte_size)}</small></div> },
      { title: "更新时间（北京）", width: 145, render: (_, item) => dataTime(item.updated_at || item.created_at) },
      { title: "操作", width: 74, fixed: "right", render: (_, item) => <Button size="small" type="link" onClick={() => setSelected(item)}>{item.kind === "prompts" && definitions.some((entry) => (entry.name || entry.key) === item.key) ? "编辑" : "查看"}</Button> },
    ]} />
    <Collapse ghost className="knowledge-global-events" items={[{ key: "events", label: "最近更新", children: <Events userId={userId} compact /> }]} destroyOnHidden />
    {overview.data ? <div className="knowledge-directory">
      {overview.data.root_path ? <Text copyable>{overview.data.root_path}</Text> : null}
      <small>缓存 {formatDataSize(overview.data.bytes?.estimated_total)} · 最近更新 {dataTime(overview.data.last_updated_at)} · 版本与操作记录长期保留</small>
    </div> : null}
    {selected ? <DocumentDrawer key={`${selected.kind}:${selected.key}`} item={selected} userId={userId} definitions={definitions} onClose={() => setSelected(null)} onChanged={refresh} /> : null}
  </div>;
}
