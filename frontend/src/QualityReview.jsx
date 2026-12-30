import { useState } from "react";
import { Alert, Button, Input, InputNumber, Popconfirm, Space, Switch, Table, Typography } from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { client, getApiErrorMessage } from "./api.js";
import { trackingTime } from "./trackingViewModel.js";
import { knowledgeKey, shortRevision } from "./knowledgeCacheViewModel.js";

const base = "/data-center/knowledge/quality";
const historyColumns = [
  {title:"批次", render:(_, r) => <>{trackingTime(r.started)}<br/>{r.draft ? "草稿" : "已启用"} · {shortRevision(r.version)}</>},
  {title:"模型", dataIndex:"model"},
  {title:"通过 / 已测", render: (_, r) => <>{r.counts.passed || 0} / {r.items.length}
    {r.status !== "completed" && <div>{r.status === "failed" ? "请求失败" : "未完成"}</div>}</>},
  {title:"漏报 / 误报", render: (_, r) => (r.counts.miss || 0) + " / " + (r.counts.false_positive || 0)},
  {title:"结构或引用错误", render: (_, r) => r.counts.invalid || 0},
  {title:"总耗时", render: (_, r) => (r.items.reduce((sum, i) => sum + i.ms, 0) / 1000).toFixed(1) + " 秒"},
  {title:"Tokens", render: (_, r) => r.tokens ?? "—"},
  {title:"估算（元）", render: (_, r) => r.cost ?? "—"},
];

function RecentComparison({ runs, suite }) {
  const [current, previous] = runs.filter(r => r.status === "completed" && r.suite === suite);
  if (!previous) return null;
  const wasPassing = new Set(previous.items.filter(i => i.code === "passed").map(i => i.name));
  const gained = current.items.filter(i => i.code === "passed" && !wasPassing.has(i.name));
  const lost = current.items.filter(i => i.code !== "passed" && wasPassing.has(i.name));
  const names = rows => rows.map(i => i.name).join("、") || "无";
  return <div className="data-caption" aria-label="最近两次完整评测对比">
    <strong>最近两次完整评测</strong>　{previous.model}（{shortRevision(previous.version)}）→ {current.model}（{shortRevision(current.version)}）
    <div>新增通过　{names(gained)}</div>
    <div>原先通过、本次未通过　{names(lost)}</div>
  </div>;
}

async function downloadConfig() {
  const { data } = await client.get(base + "/promptfoo");
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "promptfooconfig.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export default function QualityReview({ userId, definition }) {
  const cache = useQueryClient();
  const [draft, setDraft] = useState(null);
  const [input, setInput] = useState(null);
  const [output, setOutput] = useState(null);
  const queryKey = knowledgeKey(userId, "evaluation");
  const query = useQuery({queryKey, queryFn: ({signal}) => client.get(base, {signal}).then(r => r.data), refetchOnWindowFocus:false});
  const data = query.data;
  const download = useMutation({mutationFn:downloadConfig, retry:false});
  const run = useMutation({
    mutationFn: () => client.post(base, {
      id: Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join(""),
      draft, expected_version: data.version, input_rate: input, output_rate: output,
    }, {timeout: 660000}).then(r => r.data),
    retry: false, onSettled: () => cache.invalidateQueries({queryKey}),
  });
  const error = query.error || download.error || run.error;
  return <div>
    <p className="data-caption">使用六条固定测试，检查同名误报、合同进展漏报和原文引用。只发送当前提示词与合成样本，草稿不会自动启用。</p>
    {error && <Alert type="error" message={getApiErrorMessage(error)} />}
    {data && <>
      <Space wrap>
        <strong>{data.model || "未配置模型"}</strong>
        <span>今日请求 {data.used} / {data.limit}</span>
        <Button onClick={() => query.refetch()} loading={query.isFetching}>刷新记录</Button>
        <Button onClick={() => download.mutate()} loading={download.isPending}>导出 Promptfoo 配置</Button>
      </Space>
      <details style={{marginBlock:12}}><summary>查看样本与导出说明 · {data.suite}</summary>
        <p>相关性测试固定使用 60 分门槛。导出文件含已启用的提示词和测试数据，不含接口密钥或草稿。使用前请在本地核对模型和服务地址。</p>
        {data.cases.map(c => <p key={c.name}>{c.name} · {c.expected ? "相关" : "无关"}　{c.title}</p>)}
      </details>
      <Space wrap>
        <Switch checked={draft !== null} aria-label="评测相关性提示词草稿" disabled={run.isPending || !definition}
          onChange={on => setDraft(on ? definition.content : null)} /> 评测相关性提示词草稿
        <InputNumber placeholder="输入单价" aria-label="输入单价" min={0} value={input} onChange={setInput} />
        <InputNumber placeholder="输出单价" aria-label="输出单价" min={0} value={output} onChange={setOutput} />
        <span>元 / 百万 tokens（可选）</span>
        <Popconfirm title="执行一批模型评测？" description="最多 6 次请求，将计入供应商费用。" okText="开始评测" cancelText="取消" onConfirm={() => run.mutate()}>
          <Button type="primary" disabled={!data.configured || data.limit-data.used<6 || (draft!==null && !draft.trim())}
            loading={run.isPending}>{draft === null ? "评测当前版本" : "评测草稿"}</Button>
        </Popconfirm>
      </Space>
      {draft !== null && <Input.TextArea aria-label="相关性提示词草稿" rows={6} maxLength={20000} value={draft}
        disabled={run.isPending} onChange={e => setDraft(e.target.value)} style={{marginTop:12}} />}
      {run.data?.status === "failed" && <Alert type="warning" message="请求失败，剩余样本已停止。请检查模型配置和运行日志。" />}
      <RecentComparison runs={data.runs} suite={data.suite} />
      <Table style={{marginTop:14}} size="small" scroll={{x:920}} rowKey="id" dataSource={data.runs}
        columns={historyColumns} locale={{emptyText:"暂无评测记录"}} expandable={{expandedRowRender:r =>
          <div>{r.items.map(i => <p key={i.name}>{i.name}　{i.status}　{i.ms} ms　{i.total_tokens ?? "—"} tokens</p>)}
            <Typography.Text type="secondary">输入 / 输出单价 {r.input_rate ?? "—"} / {r.output_rate ?? "—"} 元每百万 tokens</Typography.Text>
          </div>}} />
    </>}
  </div>;
}
