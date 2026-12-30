import { useState } from "react";
import { Alert, Button, Collapse, Segmented, Space, Table, Typography } from "antd";
import { useQuery } from "@tanstack/react-query";
import { client, getApiErrorMessage } from "./api.js";

function Results({ userKey, screenId }) {
  const [horizon, setHorizon] = useState(20);
  const query = useQuery({
    queryKey: ["factor-review", userKey, screenId, horizon],
    queryFn: ({ signal }) => client.get("/portfolio/screens/" + encodeURIComponent(screenId) + "/review",
      { params: { horizon }, signal }).then(r => r.data),
    staleTime: 60_000, retry: false, refetchOnWindowFocus: false,
  });
  const data = query.data;
  return <>
    <Space wrap>
      <Segmented aria-label="验证周期" value={horizon} onChange={setHorizon}
        options={[5,10,20].map(value => ({ value, label: value + " 日" }))} />
      <Button onClick={() => query.refetch()} loading={query.isFetching}>重新核对</Button>
      {data && <Typography.Text type="secondary">{data.days} 个扫描日 · {data.pending} 项待到期 · {data.missing} 项资料不足</Typography.Text>}
    </Space>
    <p>取最近 100 次扫描中相同条件和股票池的每日最后一次记录。按扫描前沪深 300 近 20 日涨跌幅划分阶段，±3% 以内为震荡。</p>
    {query.error && <Alert type="warning" message={getApiErrorMessage(query.error)} />}
    <Table size="small" scroll={{ x: 590 }} loading={query.isPending} dataSource={data?.items || []}
      locale={{ emptyText: "暂无可比较的已到期样本" }} rowKey={r => r.label + r.period}
      columns={[
        { title: "筛选条件", dataIndex: "label" }, { title: "市场阶段", dataIndex: "period" },
        { title: "满足 / 未满足", render: (_, r) => r.matched + " / " + r.excluded },
        { title: "满足组平均涨跌", dataIndex: "mean_pct", render: v => v == null ? "—" : v + "%" },
        { title: "两组差（百分点）", dataIndex: "spread_pct", render: v => v ?? "—" },
      ]} />
    <Typography.Text type="secondary">每只股票从扫描后的首次可交易开盘观察到期末收盘，按股票和扫描日等权。各条件分别比较，窗口可能重叠，未扣成本。</Typography.Text>
  </>;
}

export default function FactorReview(props) {
  return <Collapse style={{ marginTop: 16 }} destroyOnHidden items={[
    { key: "factors", label: "因子有效性 · 查看入选与未入选的后续表现", children: <Results {...props} /> },
  ]} />;
}
