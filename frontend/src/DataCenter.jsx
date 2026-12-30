import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Badge, Button, Drawer, Form, Grid, Input, InputNumber,
  Layout, Popconfirm, Select, Space, Spin, Switch, Table, Tabs, Tag, Typography,
} from "antd";
import ReloadOutlined from "@ant-design/icons/es/icons/ReloadOutlined";
import SettingOutlined from "@ant-design/icons/es/icons/SettingOutlined";
import CloudDownloadOutlined from "@ant-design/icons/es/icons/CloudDownloadOutlined";
import UndoOutlined from "@ant-design/icons/es/icons/UndoOutlined";
import LinkOutlined from "@ant-design/icons/es/icons/LinkOutlined";
import DisplayRefreshControl, { useDisplayPolling } from "./DisplayRefreshControl.jsx";
import AppToolbar from "./AppToolbar.jsx";
import KnowledgeCachePanel from "./KnowledgeCachePanel.jsx";
import { ConfigConsoleButton } from "./ConfigConsole.jsx";
import { useAuth } from "./AuthContext.jsx";
import { safeUrl } from "./components/format.js";
import * as api from "./api.js";
import {
  cacheOperationNotice, cachePolicyPayload, categoryOptions, collectionConfigPayload, collectionConfigValues, collectionRuntime, sourceScheduleLabel, collectionServiceNotice, collectionStatus, collectionSubmissionNotice, DATA_LIFECYCLE_OPTIONS,
  dataCenterQueryKey, dataTime, fileQueryParams, fileRoleLabel, formatDataFiles, formatDataSize,
  quarantineSummary, retentionInfo, sourceOptions, sourceMinimumInterval,
} from "./dataCenterViewModel.js";
import "./DataCenter.css";

const { Title, Paragraph, Text } = Typography;
const EMPTY = [];
const numberText = (value) => typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("zh-CN") : "—";

function tabLabel(label, short) {
  return <><span className="data-tab-label">{label}</span><span className="data-tab-short" aria-hidden="true">{short}</span></>;
}

function QueryError({ query, title }) {
  return query.isError ? <Alert className="data-banner" type="warning" showIcon message={title || api.getApiErrorMessage(query.error)} description={title ? api.getApiErrorMessage(query.error) : undefined} action={<Button size="small" loading={query.isFetching} onClick={() => void query.refetch()}>重试</Button>} /> : null;
}

function Status({ item }) {
  const status = collectionStatus(item);
  return <Badge status={status.color} text={status.label} />;
}

function sourceDescription(source) {
  return source.id === "public_market" ? source.description?.replace("；无需自选股，后台增量归档与预热行情。", "。") : source.description;
}

function SourceName({ source }) {
  const url = safeUrl(source.url);
  return url ? <a href={url} target="_blank" rel="noopener noreferrer">{source.name || source.id} <LinkOutlined aria-hidden="true" /></a> : <span>{source.name || source.id}</span>;
}

function SourceSchedule({ source, form }) {
  const mode = Form.useWatch(["sources", source.id, "schedule_mode"], form) || "interval";
  return <div className="data-source-config" key={source.id}>
    <div className="data-source-config-name"><SourceName source={source} /><Text type="secondary">{sourceDescription(source) || source.category}</Text></div>
    <Form.Item name={["sources", source.id, "enabled"]} valuePropName="checked" className="data-source-switch"><Switch aria-label={`启用${source.name || source.id}`} size="small" /></Form.Item>
    <div className="data-source-schedule-fields"><Form.Item name={["sources", source.id, "schedule_mode"]}><Select aria-label={`${source.name || source.id}计划方式`} options={[{ value: "daily", label: "每日定时" }, { value: "interval", label: "按间隔" }]} /></Form.Item>
      <Form.Item hidden={mode !== "daily"} name={["sources", source.id, "daily_at"]} rules={[{ required: true, message: "请选择北京时间" }]}><Input type="time" aria-label={`${source.name || source.id}每日时间（北京）`} /></Form.Item><Form.Item hidden={mode === "daily"} name={["sources", source.id, "interval_minutes"]} rules={[{ required: true, message: "请输入间隔" }]}><InputNumber aria-label={`${source.name || source.id}采集间隔（分钟）`} min={sourceMinimumInterval(source)} max={43200} precision={0} /></Form.Item>
    </div>
  </div>;
}

function CollectionForm({ config, sources, onSave, pending }) {
  const [form] = Form.useForm();
  return <Form form={form} layout="vertical" initialValues={collectionConfigValues(config)} onFinish={onSave} className="data-config-form">
    <Paragraph className="data-caption">本机账户共用计划，关闭页面后仍会采集。</Paragraph>
    <div className="data-config-switches">
      <Form.Item name="enabled" label="公共数据自动采集" valuePropName="checked"><Switch /></Form.Item>
      <Form.Item name="use_watchlists" label="纳入各账户自选股" valuePropName="checked"><Switch /></Form.Item>
      <Form.Item name="rag_enabled" label="允许研究助手检索采集资料" valuePropName="checked"><Switch /></Form.Item>
    </div>
    <Title level={5}>资源限额</Title>
    <div className="data-config-numbers">
      <Form.Item name="daily_job_limit" label="每日采集任务上限" extra="不含海外快讯，每个任务可多次请求" rules={[{ required: true, message: "请输入每日任务上限" }]}><InputNumber aria-label="每日采集任务上限" min={1} max={1000} precision={0} /></Form.Item>
      <Form.Item name="max_symbols_per_cycle" label="每轮股票数" extra="超出部分顺延" rules={[{ required: true, message: "请输入每轮股票数" }]}><InputNumber aria-label="每轮股票数" min={1} max={30} precision={0} /></Form.Item>
      <Form.Item name="min_free_disk_mb" label="磁盘剩余空间下限（MiB）" extra="低于下限时暂停采集" rules={[{ required: true, message: "请输入磁盘空间下限" }]}><InputNumber aria-label="磁盘剩余空间下限" min={128} max={102400} precision={0} /></Form.Item>
      <Form.Item name="max_concurrent_jobs" label="每类采集并发上限" extra="公共任务与海外来源分别计数" rules={[{ required: true }]}><InputNumber aria-label="每类采集并发上限" min={1} max={3} precision={0} /></Form.Item>
      <Form.Item name="max_memory_mb" label="API 进程内存软阈值（MiB）" extra="达到阈值仅暂停新任务" rules={[{ required: true }]}><InputNumber aria-label="进程内存软阈值" min={128} max={8192} precision={0} /></Form.Item>
      <Form.Item name="job_timeout_seconds" label="单任务超时（秒）" extra="超时保留已入库数据" rules={[{ required: true }]}><InputNumber aria-label="单任务超时" min={30} max={600} precision={0} /></Form.Item>
    </div>
    <Form.Item name="symbols" label="额外关注股票" extra="最多 300 个 A 股代码，以换行或逗号分隔。"><Input.TextArea aria-label="额外关注股票" rows={3} placeholder="6 位代码 + .SS、.SZ 或 .BJ" /></Form.Item>
    <Title level={5}>来源计划</Title>
    <Paragraph className="data-caption">北京时间，间隔按分钟计。</Paragraph>
    <div className="data-source-config-list">{sources.map((source) => <SourceSchedule key={source.id} source={source} form={form} />)}</div>
    <Title level={5}>海外快讯</Title><Paragraph className="data-caption">沿用以上资源限制，需在服务器启用服务。</Paragraph>
    <div className="data-config-numbers"><Form.Item name="overseas_enabled" label="海外快讯自动采集" valuePropName="checked"><Switch /></Form.Item><Form.Item name="overseas_poll_interval_sec" label="检查间隔（秒）" rules={[{ required: true }]}><InputNumber aria-label="海外后台检查间隔" min={60} max={3600} precision={0} /></Form.Item></div>
    <div className="data-form-actions"><Button type="primary" htmlType="submit" loading={pending}>保存配置</Button></div>
  </Form>;
}

function fileIdentity(item) {
  const role = fileRoleLabel(item);
  return <div className="data-file-identity">
    <Text className="data-file-path" copyable={{ text: item.path }}>{item.path}</Text>
    {role ? <span>{role}</span> : null}
  </div>;
}

function retentionLabel(item) {
  if (item.storage_role === "quarantine") return "可恢复回收区";
  if (item.rebuildable) return item.expired ? "缓存已到期" : "可再生成";
  return item.protected ? "长期保护" : retentionInfo(item.retention);
}

const fileSourceLabels = new Map([
  ["runtime", "运行监测"], ["knowledge_cache_store", "知识库"], ["research_archive", "研究归档"],
  ["data_center", "数据中心"], ["local_cache", "本地缓存"], ["user", "用户"], ["scheduler_or_user", "定时任务或用户"],
]);

function FileInventory({ userId, categories, sources }) {
  const compact = Grid.useBreakpoint().sm === false;
  const [filters, setFilters] = useState({ page: 1, pageSize: 20 });
  const params = useMemo(() => fileQueryParams(filters), [filters]);
  const files = useQuery({ queryKey: dataCenterQueryKey(userId, "files", params), queryFn: ({ signal }) => api.getLocalDataFiles(params, { signal }), refetchOnWindowFocus: false });
  const categoryName = (item) => categories.find((entry) => entry.id === item.category)?.label || item.category_label || item.category || "其他";
  const sourceName = (id) => sources.find((entry) => entry.id === id)?.name || fileSourceLabels.get(id) || id;
  const updateFilter = (key, value) => setFilters((current) => ({ ...current, [key]: value, page: 1 }));
  return <>
    <div className="data-file-filters" aria-label="文件筛选">
      <label><span>资产分类</span><Select aria-label="资产分类筛选" allowClear placeholder="全部分类" options={categoryOptions(categories)} value={filters.category} onChange={(value) => updateFilter("category", value)} /></label>
      <label><span>采集来源</span><Select aria-label="文件来源筛选" allowClear showSearch placeholder="全部来源" options={files.data?.sources ? files.data.sources.map((value) => ({ value, label: sourceName(value) })) : sourceOptions(sources)} value={filters.source} onChange={(value) => updateFilter("source", value)} /></label>
      <label><span>保留方式</span><Select aria-label="保留方式筛选" allowClear placeholder="全部方式" options={DATA_LIFECYCLE_OPTIONS} value={filters.lifecycle} onChange={(value) => updateFilter("lifecycle", value)} /></label>
      <label className="data-file-search"><span>搜索文件</span><Input.Search aria-label="搜索本地文件" placeholder="路径或名称" maxLength={200} allowClear onSearch={(value) => updateFilter("q", value)} enterButton /></label>
    </div>
    <QueryError query={files} title="文件索引读取失败" />
    <Table className="data-file-table" size="small" loading={files.isLoading} dataSource={files.data?.items || EMPTY} rowKey="path" scroll={compact ? undefined : { x: 900 }}
      pagination={{ current: filters.page, pageSize: filters.pageSize, total: files.data?.total || 0, showSizeChanger: true, pageSizeOptions: [20, 50, 100], showTotal: (total) => `共 ${total} 个文件`, onChange: (page, pageSize) => setFilters((current) => ({ ...current, page: pageSize === current.pageSize ? page : 1, pageSize })) }}
      columns={compact ? [{
        title: "文件（北京时间）", key: "file", render: (_, item) => <div>
          {fileIdentity(item)}
          <div className="data-file-meta">{[categoryName(item), formatDataSize(item.size_bytes), sourceName(item.source)].filter(Boolean).join(" · ")}</div>
          <div className="data-file-meta">更新 {dataTime(item.updated_at)} · {retentionLabel(item)}{item.expires_at ? ` · ${dataTime(item.expires_at)} 到期` : ""}</div>
        </div>,
      }] : [
        { title: "相对路径", key: "path", width: 360, render: (_, item) => fileIdentity(item) },
        { title: "分类", key: "category", width: 130, render: (_, item) => categoryName(item) },
        { title: "来源", key: "source", width: 145, render: (_, item) => sourceName(item.source) || "—" },
        { title: "大小", key: "size_bytes", width: 100, render: (_, item) => formatDataSize(item.size_bytes) },
        { title: "最近更新（北京）", key: "updated_at", width: 145, render: (_, item) => dataTime(item.updated_at) },
        { title: "保留方式", key: "retention", width: 130, render: (_, item) => <Space direction="vertical" size={4}><Text type={item.expired ? "warning" : "secondary"}>{retentionLabel(item)}</Text>{item.expires_at ? <Text type="secondary" className="data-expiry">{dataTime(item.expires_at)} 到期</Text> : null}</Space> },
      ]}
      locale={{ emptyText: files.isError || files.isLoading ? null : (params.category || params.q || params.source || params.lifecycle) ? "没有匹配文件，请调整筛选条件" : "暂无文件，请先重建索引" }} />
  </>;
}

function CollectedRecords({ userId, sources, onOpenCollection }) {
  const [source, setSource] = useState();
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const params = useMemo(() => ({ offset: (page - 1) * 20, limit: 20, ...(source ? { source_id: source } : {}), ...(search ? { q: search } : {}) }), [source, search, page]);
  const records = useQuery({ queryKey: dataCenterQueryKey(userId, "records", params), queryFn: ({ signal }) => api.getCollectedDataRecords(params, { signal }), refetchOnWindowFocus: false });
  return <>
    <div className="data-record-filters"><label><span>采集来源</span><Select aria-label="资料来源筛选" allowClear placeholder="全部来源" options={sourceOptions(sources)} value={source} onChange={(value) => { setSource(value); setPage(1); }} /></label><label><span>搜索资料</span><Input.Search aria-label="搜索已采集资料" placeholder="资料标题或内容关键词" maxLength={500} allowClear onSearch={(value) => { setSearch(value.trim()); setPage(1); }} enterButton /></label></div>
    <QueryError query={records} title="已采集资料读取失败" />
    {records.isSuccess && records.data?.items?.length === 0 && page === 1 ?
      <div className="data-empty" role="status">
        {source || search ? "没有匹配资料，请调整筛选条件" :
          <>暂无采集资料<Button type="link" onClick={onOpenCollection}>查看采集任务</Button></>}
      </div> :
    <Table size="small" rowKey={(item) => item.revision_id || item.citation} dataSource={records.data?.items || EMPTY} loading={records.isLoading} scroll={{ x: 850 }} pagination={{ current: page, pageSize: 20, total: records.data?.total || 0, showSizeChanger: false, showTotal: (total) => `共 ${total} 条资料`, onChange: setPage }} columns={[
      { title: "资料", key: "title", width: 330, render: (_, item) => <div className="data-record-title"><Text strong>{item.title}</Text><Text type="secondary">{sources.find((entry) => entry.id === item.source_id)?.name || item.source || item.source_id}</Text></div> },
      { title: "数据时期", key: "period", width: 150, render: (_, item) => item.period || "来源未提供" },
      { title: "数值", key: "value", width: 130, render: (_, item) => item.value === null || item.value === undefined || item.value === "" ? "—" : `${item.value}${item.unit ? ` ${item.unit}` : ""}` },
      { title: "发布时间（北京）", key: "published", width: 150, render: (_, item) => dataTime(item.published_at) },
      { title: "采集时间（北京）", key: "observed", width: 150, render: (_, item) => dataTime(item.observed_at) },
    ]} expandable={{ expandedRowRender: (item) => <div className="data-record-detail"><Paragraph>{item.text || "暂无摘要"}</Paragraph><div><Text type="secondary">来源链接：</Text>{safeUrl(item.source_url) ? <a href={safeUrl(item.source_url)} target="_blank" rel="noopener noreferrer">查看原文 <LinkOutlined /></a> : <Text type="secondary">未提供</Text>}</div><div><Text type="secondary">引用：</Text><Text className="data-file-path" copyable={item.citation ? { text: item.citation } : false}>{item.citation || item.revision_id}</Text></div><div><Text type="secondary">采集批次：</Text><Text className="data-file-path">{item.batch_id || "—"}</Text></div></div> }} locale={{ emptyText: records.isError || records.isLoading ? null : "暂无资料" }} />}
  </>;
}

function TrainingCoverage({ coverage, sourceId }) {
  const item = coverage.data?.items?.find((row) => row.source_id === sourceId);
  if (!item) return null;
  if (item.bars === 0 && !item.failed && !item.pending) return <span className="data-caption">暂无训练行情，采集后可选训练起点。</span>;
  const samples = Object.entries(item.samples || {});
  return <dl className="data-source-metadata">
    <div><dt>已入库股票 / K 线</dt><dd>{numberText(item.symbols)} 只 / {numberText(item.bars)} 根</dd></div>
    <div><dt>实际覆盖范围</dt><dd>{item.bars === 0 ? "待采集" : item.start_date && item.end_date ? `${item.start_date} 至 ${item.end_date}` : "—"}</dd></div>
    <div><dt>训练时长 / 可选起点</dt><dd>{samples.length ? samples.map(([days, count]) => <div key={days}>{days} 天 · {numberText(count)} 个</div>) : "—"}</dd></div>
    <div><dt>采集失败 / 等待补采</dt><dd>{numberText(item.failed)} 只 / {numberText(item.pending)} 只</dd></div>
  </dl>;
}

function CollectionMonitor({ sources, jobs, onCollect, collecting, config, worker, coverage }) {
  const runtime = collectionRuntime(config, worker, jobs.isError);
  const activeJobs = (jobs.data?.items || EMPTY).filter((job) => ["running", "queued"].includes(job.status));
  const serviceNotice = collectionServiceNotice(worker);
  return <>
    {serviceNotice ? <Paragraph className="data-caption">{serviceNotice}</Paragraph> :
      runtime.description && !jobs.isError ? <Paragraph className="data-caption">{runtime.description}</Paragraph> : null}
    {worker?.active_jobs?.length ? <Paragraph className="data-caption">采集中 · {worker.active_jobs.map((job) => sources.find((source) => source.id === job.source_id)?.name || job.source_id).join("、")}</Paragraph> : null}
    {config || worker ? <details className="data-resources" open={worker?.resources?.pressure || undefined}>
      <summary>资源用量与限制</summary>
      <div className="data-resource-strip">
        <span>每类并发上限 {worker?.max_concurrent_jobs ?? config?.max_concurrent_jobs ?? "—"}</span>
        <span>单任务超时 {config?.job_timeout_seconds ?? "—"} 秒</span>
        <span>磁盘下限 {config?.min_free_disk_mb ?? "—"} MiB</span>
        <span>{worker?.resources?.supported === false ? "进程内存读取不可用" : `API 内存 / 软阈值 ${worker?.resources?.rss_mb == null ? "—" : Number(worker.resources.rss_mb).toFixed(0)} / ${worker?.resources?.limit_mb ?? config?.max_memory_mb ?? "—"} MiB`}</span>
      </div>
    </details> : null}
    <QueryError query={coverage} title="训练行情覆盖读取失败" />
    {coverage.data?.size_bytes > 0 ? <p className="data-caption">训练行情库 {formatDataSize(coverage.data.size_bytes)} · 仅完整交易日可作起点</p> : null}
    {jobs.isLoading ? <Spin /> : !sources.length && !jobs.isError ? <p className="data-caption">暂无来源，请检查采集计划。</p> : null}
    {sources.map((source) => {
      const active = activeJobs.find((job) => job.source_id === source.id);
      return <article className="data-source-row" key={source.id}>
        <div className="data-source-info">
          <div className="data-source-name"><SourceName source={source} /><Status item={active || source} /></div>
          {source.description ? <span className="data-caption">{sourceDescription(source)}</span> : null}
          {source.error_code ? <span className="data-source-error">{source.error_code}</span> : null}
        </div>
        <div className="data-source-stats">
          <dl className="data-source-metadata">
            <div><dt>自动采集</dt><dd>{sourceScheduleLabel(source, config, worker)}</dd></div>
            <div><dt>计划时间</dt><dd>{source.enabled && config?.enabled !== false && worker?.enabled !== false && worker?.automatic_enabled !== false ? dataTime(source.next_run_at) : "—"}</dd></div>
            {source.status !== "never" && <>
              <div><dt>最近成功</dt><dd>{dataTime(source.last_success_at)}</dd></div>
              <div><dt>接收 / 新增</dt><dd>{numberText(source.records_received)} / {numberText(source.records_added)}</dd></div>
            </>}
            {source.total_symbols > 0 ? <div><dt>股票完成 / 总数</dt><dd>{numberText(source.completed_symbols)} / {numberText(source.total_symbols)} · 待处理 {numberText(source.pending_symbols)}</dd></div> : null}
            {source.retry_at ? <div><dt>失败重试</dt><dd>{dataTime(source.retry_at)}</dd></div> : null}
            {source.last_scheduled_for ? <div><dt>最近计划日</dt><dd>{dataTime(source.last_scheduled_for)}</dd></div> : null}
          </dl>
          {source.id.startsWith("training_") && <TrainingCoverage coverage={coverage} sourceId={source.id} />}
        </div>
        <Button size="small" disabled={collecting || Boolean(active)} onClick={() => onCollect([source.id])}>采集一次</Button>
      </article>;
    })}
    {!jobs.isLoading && (!jobs.isError || jobs.data?.items?.length > 0) ? <>
    <div className="data-section-intro data-jobs-heading"><Title level={4}>最近任务</Title><Text className="data-caption">北京时间</Text></div>
    <Table size="small" rowKey="id" dataSource={jobs.data?.items || EMPTY} scroll={{ x: 760 }} pagination={{ pageSize: 8, hideOnSinglePage: true }} columns={[
      { title: "来源", key: "source", render: (_, job) => sources.find((source) => source.id === job.source_id)?.name || job.source_id },
      { title: "状态", key: "status", render: (_, job) => <Status item={job} /> },
      { title: "提交 / 完成", key: "time", render: (_, job) => <div className="data-time-pair"><span>{dataTime(job.queued_at)}</span><Text type="secondary">{job.finished_at ? dataTime(job.finished_at) : "尚未完成"}</Text></div> },
      { title: "接收 / 新增", key: "records", render: (_, job) => `${numberText(job.records_received)} / ${numberText(job.records_added)}` },
      { title: "结果说明", key: "error", render: (_, job) => job.error_code || (job.status === "success" ? "已入库" : "—") },
    ]} locale={{ emptyText: "暂无任务，可手动采集或设置采集计划" }} />
    </> : null}
  </>;
}

function CacheManager({ userId, onChanged }) {
  const { message } = AntApp.useApp();
  const [plan, setPlan] = useState(null);
  const [policyOpen, setPolicyOpen] = useState(false);
  const [trashPage, setTrashPage] = useState(1);
  const policy = useQuery({ queryKey: dataCenterQueryKey(userId, "cache-policy"), queryFn: ({ signal }) => api.getLocalCachePolicy({ signal }) });
  const trash = useQuery({ queryKey: dataCenterQueryKey(userId, "trash", { page: trashPage }), queryFn: ({ signal }) => api.getLocalDataTrash({ signal, offset: (trashPage - 1) * 8, limit: 8 }) });
  const preview = useMutation({ mutationFn: api.previewLocalCacheCleanup, onSuccess: setPlan, onError: (error) => message.error(api.getApiErrorMessage(error)) });
  const savePolicy = useMutation({ mutationFn: (values) => api.updateLocalCachePolicy(cachePolicyPayload(values)), onSuccess: () => { setPlan(null); setPolicyOpen(false); message.success("缓存策略已保存。"); onChanged(); void policy.refetch(); }, onError: (error) => message.error(error?.response ? api.getApiErrorMessage(error) : error.message) });
  const apply = useMutation({ mutationFn: () => api.applyLocalCacheCleanup(plan.plan_id), onSuccess: (result) => { setPlan(null); const skipped = (result.items || []).filter((item) => item.status === "skipped").length; message[skipped ? "warning" : "success"](`已回收 ${numberText(result.moved_files)} 个缓存文件${skipped ? `，${skipped} 个文件因状态变化被跳过` : ""}。`); onChanged(); void trash.refetch(); }, onError: (error) => { message.error(api.getApiErrorMessage(error)); setPlan(null); } });
  const restore = useMutation({ mutationFn: api.restoreLocalDataTrash, onSuccess: (result) => { const notice = cacheOperationNotice("restore", result); message[notice.type](notice.text); onChanged(); void trash.refetch(); }, onError: (error) => message.error(api.getApiErrorMessage(error)) });
  const purge = useMutation({ mutationFn: api.deleteLocalDataTrash, onSuccess: (result) => { const notice = cacheOperationNotice("purge", result); message[notice.type](notice.text); onChanged(); void trash.refetch(); }, onError: (error) => message.error(api.getApiErrorMessage(error)) });
  return <>
    <QueryError query={policy} title="缓存策略读取失败" />
    <div className="data-section-intro">
      <div>
        <Title level={4}>清理可再生成的缓存</Title>
        {policy.data ? <span className="data-caption">自动回收{policy.data.enabled === true ? "已启用" : policy.data.enabled === false ? "未启用" : "—"} · 活跃缓存预算 {formatDataSize(policy.data.budget_bytes)}</span> : null}
      </div>
      <Space wrap>
        <Button onClick={() => setPolicyOpen(true)}>缓存策略</Button>
        <Button type={plan ? "default" : "primary"} loading={preview.isPending} onClick={() => preview.mutate()}>预览清理</Button>
      </Space>
    </div>
    {plan ? <section className="data-cleanup-plan">
      <div className="data-section-intro"><Title level={4}>清理预览</Title><Text>{formatDataSize(plan.total_bytes)}</Text></div>
      <Paragraph className="data-caption">{numberText(plan.total_files ?? plan.items?.length)} 个候选文件 · 预览有效至 {dataTime(plan.expires_at)}。{plan.over_budget_bytes > 0 ? `活跃缓存超出预算 ${formatDataSize(plan.over_budget_bytes)}。` : ""}</Paragraph>
      <Table size="small" dataSource={plan.items || EMPTY} rowKey="path" pagination={{ pageSize: 6, hideOnSinglePage: true }} scroll={{ x: 540 }} columns={[
        { title: "路径", dataIndex: "path", render: (value) => <Text className="data-file-path">{value}</Text> },
        { title: "大小", dataIndex: "size_bytes", render: formatDataSize },
        { title: "原因", key: "reason", render: (_, item) => item.reason || "符合缓存保留策略" },
      ]} locale={{ emptyText: "当前没有符合条件的缓存" }} />
      {plan.skipped?.length ? <Paragraph className="data-caption">{plan.skipped.length} 项不符合清理条件。</Paragraph> : null}
      <p className="data-caption">回收后可恢复，永久删除后才释放空间。</p>
      <Space className="data-plan-actions"><Button type="primary" loading={apply.isPending} disabled={!plan.items?.length} onClick={() => apply.mutate()}>移入回收区</Button><Button disabled={apply.isPending} onClick={() => setPlan(null)}>关闭预览</Button></Space>
    </section> : null}
    {trash.data?.items?.length ? <>
      <Title level={4} className="data-trash-heading">缓存回收区</Title>
      <Paragraph className="data-caption">恢复时同名冲突项保留在回收区。永久删除后才释放空间。</Paragraph>
    </> : null}
    {purge.data?.skipped?.length ? <Alert className="data-banner" type="warning" showIcon message="部分回收文件已保留" description={<div className="data-trash-details">{purge.data.skipped.map((item) => <div key={item.path}><Text className="data-file-path">{item.path}</Text><span>{item.reason}</span></div>)}</div>} /> : null}
    <QueryError query={trash} title="缓存回收区读取失败" />
    {trash.isSuccess && trash.data?.items?.length === 0 && trashPage === 1 ?
      <p className="data-caption" role="status">回收区为空</p> :
    <Table rowKey={(batch) => batch.batch_id || batch.id} size="small" loading={trash.isLoading} dataSource={trash.data?.items || EMPTY} scroll={{ x: 680 }} pagination={{ current: trashPage, pageSize: 8, total: trash.data?.total || 0, showSizeChanger: false, hideOnSinglePage: true, onChange: setTrashPage }} expandable={{ expandedRowRender: (batch) => <div className="data-trash-details">{(batch.items || []).map((item) => <div key={item.path}><Text className="data-file-path">{item.path}</Text><Text type={item.restore_error || item.purge_error || item.error ? "warning" : "secondary"}>{item.restore_error || item.purge_error || item.error || ({ restored: "已恢复", quarantined: "在回收区", skipped: "已跳过", pending: "待处理", purged: "已永久删除" }[item.status] || item.status)}</Text></div>)}</div> }} columns={[
      { title: "回收批次", key: "id", render: (_, batch) => <Text code>{batch.batch_id || batch.id}</Text> },
      { title: "回收时间", key: "created", render: (_, batch) => dataTime(batch.created_at) },
      { title: "待恢复 / 大小", key: "size", render: (_, batch) => { const summary = quarantineSummary(batch); return `${numberText(summary.remaining)} / ${formatDataSize(summary.remainingBytes)}`; } },
      { title: "状态", key: "status", render: (_, batch) => { const summary = quarantineSummary(batch); return summary.remaining === null ? "—" : summary.conflicts ? <Tag color="warning">{summary.conflicts} 项恢复冲突</Tag> : summary.canRestore ? <Tag>可恢复</Tag> : <Tag color="success">处理完成</Tag>; } },
      { title: "操作", key: "action", width: 200, render: (_, batch) => <Space size={8}><Button size="small" icon={<UndoOutlined />} disabled={!quarantineSummary(batch).canRestore || restore.isPending || purge.isPending} loading={restore.isPending && restore.variables === (batch.batch_id || batch.id)} onClick={() => restore.mutate(batch.batch_id || batch.id)}>恢复</Button><Popconfirm title="永久删除已回收缓存，无法恢复" description="只删除这个批次中仍在回收区的文件。" okText="永久删除" cancelText="取消" okButtonProps={{ danger: true }} onConfirm={() => purge.mutateAsync(batch.batch_id || batch.id)}><Button danger size="small" disabled={!quarantineSummary(batch).canRestore || restore.isPending || purge.isPending} loading={purge.isPending && purge.variables === (batch.batch_id || batch.id)}>永久删除</Button></Popconfirm></Space> },
    ]} locale={{ emptyText: trash.isError || trash.isLoading ? null : "回收区为空" }} />}
    <Drawer title="缓存策略" open={policyOpen} onClose={() => setPolicyOpen(false)} width={600} rootClassName="data-overlay" destroyOnHidden>
      <QueryError query={policy} />
      {policy.isLoading ? <Spin /> : policy.data ? <Form key={policy.dataUpdatedAt} layout="vertical" className="data-config-form" initialValues={{ ...policy.data, budget_mib: policy.data.budget_bytes / 1024 ** 2, max_batch_mib: policy.data.max_batch_bytes / 1024 ** 2 }} onFinish={(values) => savePolicy.mutate(values)}>
        <Form.Item name="enabled" label="到期缓存自动移入回收区" valuePropName="checked"><Switch /></Form.Item>
        <div className="data-config-numbers"><Form.Item name="budget_mib" label="活跃缓存预算（MiB）" extra="仅用于监控容量" rules={[{ required: true }]}><InputNumber min={64} max={1048576} precision={0} /></Form.Item><Form.Item name="max_batch_mib" label="每批最大容量（MiB）" rules={[{ required: true }]}><InputNumber min={1} max={2048} precision={0} /></Form.Item><Form.Item name="max_batch_files" label="每批最多文件数" rules={[{ required: true }]}><InputNumber min={1} max={1000} precision={0} /></Form.Item></div>
        <Title level={5}>缓存保留天数</Title>
        <div className="data-config-numbers">{[["market_source_cache", "行情接口快照"], ["kline_bundle_cache", "K 线展示缓存"], ["tushare_daily_cache", "Tushare 接口缓存"]].map(([id, label]) => <Form.Item key={id} name={["ttl_days", id]} label={`${label}（天）`} rules={[{ required: true }]}><InputNumber min={1} max={3650} precision={0} /></Form.Item>)}</div>
        <Button type="primary" htmlType="submit" loading={savePolicy.isPending}>保存缓存策略</Button>
      </Form> : null}
    </Drawer>
  </>;
}

function DataCenterContent() {
  const { user, isAdmin, authRequired, logout } = useAuth();
  const { message } = AntApp.useApp();
  const queryClient = useQueryClient();
  const [configOpen, setConfigOpen] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab = ["collection", "files", "records", "cache", "knowledge"].includes(searchParams.get("tab")) ? searchParams.get("tab") : "collection";
  const setActiveTab = (tab) => setSearchParams((current) => { const next = new URLSearchParams(current); next.set("tab", tab); return next; }, { replace: true });
  const polling = useDisplayPolling(user?.id, "data-center", "30");
  const key = (section) => dataCenterQueryKey(user?.id, section);
  const status = useQuery({ queryKey: key("collection-status"), queryFn: ({ signal }) => api.getCollectionStatus({ signal }), enabled: isAdmin, staleTime: 15_000, refetchInterval: activeTab === "collection" ? polling.interval : false, refetchIntervalInBackground: false, refetchOnWindowFocus: false });
  const coverage = useQuery({ queryKey: key("training-coverage"), queryFn: ({ signal }) => api.getTrainingCoverage(undefined, { signal }),
    enabled: isAdmin && activeTab === "collection", staleTime: 15_000, refetchInterval: activeTab === "collection" ? polling.interval : false, refetchOnWindowFocus: false });
  const overview = useQuery({ queryKey: key("overview"), queryFn: ({ signal }) => api.getLocalDataOverview({ signal }), enabled: isAdmin && activeTab === "files", staleTime: 30_000, refetchInterval: false, refetchOnWindowFocus: false });
  const config = useQuery({ queryKey: key("config"), queryFn: ({ signal }) => api.getCollectionConfig({ signal }), enabled: isAdmin && configOpen, staleTime: 0, refetchOnWindowFocus: false });
  const configData = config.data || status.data?.config;
  const sourceItems = status.data?.sources || EMPTY;
  const jobs = { ...status, data: { items: Array.isArray(status.data?.jobs) ? status.data.jobs : status.data?.jobs?.items || EMPTY, usage: status.data?.usage } };
  const worker = status.data?.worker;
  const runtime = collectionRuntime(status.data?.config, worker, status.isError);
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ["data-center", user?.id ?? "guest"] });
  const refreshIndex = useMutation({ mutationFn: api.refreshDataAssets, onSuccess: () => { invalidate(); message.success("本地文件索引已重建。"); }, onError: (error) => message.error(api.getApiErrorMessage(error)) });
  const collect = useMutation({ mutationFn: api.startDataCollection, onSuccess: (result) => { message.info(collectionSubmissionNotice(result)); setActiveTab("collection"); invalidate(); }, onError: (error) => message.error(api.getApiErrorMessage(error)) });
  const save = useMutation({ mutationFn: (values) => api.updateCollectionConfig(collectionConfigPayload(values, sourceItems)), retry: false, onSuccess: (result) => { queryClient.setQueryData(key("config"), result); setConfigOpen(false); invalidate(); message.success("采集计划已保存。"); } });
  const categories = overview.data?.categories || EMPTY;
  const dataset = status.data?.datasets;
  const healthy = sourceItems.filter((source) => collectionStatus(source).color === "success").length;
  function refreshDisplay() {
    void status.refetch();
    if (activeTab === "collection") {
      void coverage.refetch();
      return;
    }
    if (activeTab === "files") void overview.refetch();
    const targets = activeTab === "cache" ? ["cache-policy", "trash"] : [activeTab];
    for (const section of targets) void queryClient.invalidateQueries({ queryKey: key(section) });
  }
  return <Layout className="sva-layout data-center-layout">
    <AppToolbar active="data" user={user} authRequired={authRequired} onLogout={logout} settingsAction={<ConfigConsoleButton isAdmin={isAdmin} />} />
    <Layout.Content className="data-center-content">
      <div className="data-heading">
        <div>
          <Title level={1}>数据中心</Title>
          {isAdmin && activeTab === "collection" && (worker || status.isLoading || status.isError) ? <Badge status={runtime.tone} text={runtime.label} /> : null}
        </div>
        {isAdmin ? <div className="data-heading-actions">
          {activeTab === "collection" ? <>
            <Button icon={<SettingOutlined aria-hidden="true" />} onClick={() => { save.reset(); setConfigOpen(true); }}>采集计划</Button>
            <Button type="primary" icon={<CloudDownloadOutlined aria-hidden="true" />} loading={collect.isPending} onClick={() => collect.mutate()}>立即联网采集</Button>
          </> : <Button icon={<ReloadOutlined />} loading={status.isFetching || overview.isFetching} onClick={refreshDisplay}>刷新</Button>}
        </div> : null}
      </div>
      {!isAdmin ? <Alert type="info" showIcon message="请使用管理员账户访问数据中心" /> : <>
        <QueryError query={status} title={status.data ? "采集状态读取失败，显示上次记录" : "采集状态读取失败"} />
        <Tabs className="data-workspace" activeKey={activeTab} onChange={setActiveTab} destroyOnHidden items={[
          { key: "collection", label: tabLabel("采集与任务", "采集"), children: <>
            <div className="data-section-intro">
              <div className="data-summary-band">
                {status.data?.usage ? <>
                  <span>今日任务 <strong>{numberText(status.data.usage.jobs_started)} / {numberText(status.data.config?.daily_job_limit)}</strong>（不含海外快讯）</span>
                  <span>排队 <strong>{numberText(status.data.usage.queued)}</strong></span>
                  <span>运行中 <strong>{numberText(status.data.usage.running)}</strong></span>
                </> : null}
                {sourceItems.length ? <span>最近采集成功 <strong>{healthy} / {sourceItems.length}</strong> 个来源</span> : null}
                {dataset ? <span>公共数据 <strong>{numberText(dataset.records)}</strong> 条 · {numberText(dataset.revisions)} 个历史版本</span> : null}
              </div>
              <DisplayRefreshControl polling={polling} onRefresh={refreshDisplay} refreshing={status.isFetching || coverage.isFetching} />
            </div>
            <CollectionMonitor coverage={coverage} sources={sourceItems} jobs={jobs} onCollect={(ids) => collect.mutate(ids)} collecting={collect.isPending} config={status.data?.config} worker={worker} />
          </> },
          { key: "files", label: tabLabel("文件与分类", "文件"), children: <>
            <QueryError query={overview} title="数据目录读取失败" />
            <div className="data-section-intro">
              <div>
                {overview.data?.data_root ? <Text className="data-directory-path" copyable>{overview.data.data_root}</Text> : null}
                {overview.data ? <Paragraph className="data-caption">{formatDataSize(overview.data.directory_totals?.size_bytes)} · {formatDataFiles(overview.data.directory_totals?.files)} · 索引更新 {dataTime(overview.data.index?.updated_at)}</Paragraph> : null}
              </div>
              <Button loading={refreshIndex.isPending} onClick={() => refreshIndex.mutate()}>重建本地索引</Button>
            </div>
            {categories.length ? <details className="data-resources"><summary>各分类占用空间</summary><dl className="data-category-strip">{categories.map((category) => <div className="data-category" key={category.id}>
              <dt>{category.label}</dt><dd>{formatDataSize(category.size_bytes)} · {formatDataFiles(category.files)}</dd>
            </div>)}</dl></details> : null}
            <FileInventory userId={user?.id} categories={categories} sources={sourceItems} />
          </> },
          { key: "records", label: tabLabel("已采集数据", "资料"), children: <CollectedRecords userId={user?.id} sources={sourceItems} onOpenCollection={() => setActiveTab("collection")} /> },
          { key: "cache", label: tabLabel("缓存与回收", "缓存"), children: <CacheManager userId={user?.id} onChanged={invalidate} /> },
          { key: "knowledge", label: tabLabel("知识与提示词", "知识"), children: <KnowledgeCachePanel userId={user?.id} /> },
        ]} />
      </>}
    </Layout.Content>
    <Drawer title="采集计划与资源限额" open={isAdmin && configOpen} onClose={() => setConfigOpen(false)} width={780} rootClassName="data-overlay" destroyOnHidden>
      <QueryError query={config} />{save.error ? <Alert className="data-banner" type="error" showIcon message={save.error?.response ? api.getApiErrorMessage(save.error) : save.error.message} description="请核对输入后重试。" /> : null}
      {config.isPending || status.isPending ? <Spin /> : configData ? <CollectionForm config={configData} sources={sourceItems} onSave={(values) => save.mutate(values)} pending={save.isPending} /> : null}
    </Drawer>
  </Layout>;
}
export default function DataCenter() { const { user } = useAuth(); return <DataCenterContent key={user?.id ?? "guest"} />; }
