import { useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import {
  Alert,
  Button,
  Descriptions,
  Form,
  Input,
  List,
  Modal,
  Space,
  Spin,
  Tag,
  Typography,
  App as AntApp,
} from "antd";
import { EditOutlined, ReloadOutlined } from "@ant-design/icons";
import * as api from "./api";
import { useWatchlistStockDetail } from "./hooks/useWatchlistStockDetail.js";
import { useXueqiuCompany } from "./hooks/useXueqiuCompany.js";
import { safeUrl } from "./components/format.js";

const { Text, Paragraph, Link } = Typography;
const AUTH_LABELS = {
  missing: "雪球未连接",
  expired: "雪球登录已失效",
  connected: "雪球已连接",
  anonymous: "雪球匿名连接",
  unavailable: "雪球暂不可用",
};

function stripHtml(s) {
  if (!s) return "";
  return String(s).replace(/<[^>]+>/g, "").trim();
}

function securityLabel(symbol, profile) {
  const sym = String(symbol || "").trim().toUpperCase();
  const name = String(profile?.name || "").trim();
  return name && name !== sym ? `${name}（${sym}）` : sym;
}

function formatXueqiuTime(v) {
  if (v == null || v === "") return "";
  const n = Number(v);
  const d = new Date(Number.isFinite(n) ? (n > 1e12 ? n : n * 1000) : v);
  if (Number.isNaN(d.getTime())) return String(v);
  const pad = (x) => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function mergeCompanyProfile(p, stockDetailProfile, xueqiuCompany) {
  const s = stockDetailProfile || {};
  const x = xueqiuCompany || {};
  const pick = (...vals) => {
    for (const v of vals) {
      const t = String(v ?? "").trim();
      if (t) return t;
    }
    return "";
  };
  return Object.fromEntries(["industry", "org_name", "intro", "name"].map((field) => {
    const values = p.manual_fields?.includes(field)
      ? [p[field], x[field], s[field]]
      : [x[field], p[field], s[field]];
    return [field, pick(...(field === "intro" ? values.map(stripHtml) : values))];
  }));
}

function CompanyTextBox({ multiline, children }) {
  return (
    <div
      className={
        multiline ? "ex-company-text-box ex-company-text-box--multi" : "ex-company-text-box ex-company-text-box--short"
      }
    >
      {children}
    </div>
  );
}

function SectionFreshness({ data, field }) {
  if (!data) return null;
  const fetchedAt = data.section_fetched_at?.[field];
  const cached = data.stale_fields?.includes(field);
  if (!fetchedAt && !cached) return null;
  return (
    <Text type="secondary" style={{ marginLeft: 8, fontSize: 13 }}>
      {[fetchedAt && `采集于 ${formatXueqiuTime(fetchedAt)}`, cached && "缓存"].filter(Boolean).join(" · ")}
    </Text>
  );
}

function FeedList({ items, sourceLabel }) {
  return (
    <List
      className="ex-xueqiu-feed-list"
      size="small"
      dataSource={items}
      renderItem={(item) => (
        <List.Item>
          <div className="ex-xueqiu-feed-item">
            <div className="ex-xueqiu-feed-meta">
              {item.created_at ? <Text type="secondary">{formatXueqiuTime(item.created_at)}</Text> : null}
              {item.event_type ? <Tag>{item.event_type}</Tag> : null}
              {item.source_label || sourceLabel ? <Text type="secondary">{item.source_label || sourceLabel}</Text> : null}
            </div>
            <Text strong className="ex-xueqiu-feed-title">{item.title || "—"}</Text>
            {item.message && item.message !== item.title ? (
              <Paragraph className="ex-xueqiu-feed-body" ellipsis={{ rows: 3, expandable: true, symbol: "展开" }}>
                {item.message}
              </Paragraph>
            ) : null}
            {item.text_excerpt && item.text_excerpt !== item.title && item.text_excerpt !== item.message ? (
              <Paragraph className="ex-xueqiu-feed-body" ellipsis={{ rows: 3, expandable: true, symbol: "展开" }}>
                {item.text_excerpt}
              </Paragraph>
            ) : null}
            {safeUrl(item.url) ? (
              <Link href={safeUrl(item.url)} target="_blank" rel="noreferrer">
                查看原文
              </Link>
            ) : null}
          </div>
        </List.Item>
      )}
    />
  );
}

export default function WatchlistProfilePanel({
  symbols,
  profiles,
  loading,
  refreshing,
  onRefreshAll,
  onProfilesUpdate,
  singleSymbol = null,
  embedded = false,
}) {
  const { message } = AntApp.useApp();
  const [editOpen, setEditOpen] = useState(false);
  const [editSymbol, setEditSymbol] = useState("");
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm();

  const sym = String(singleSymbol || "").trim().toUpperCase();
  const isListed = symbols.includes(sym);
  const { data: stockDetail, loading: stockDetailLoading, error: stockDetailError } = useWatchlistStockDetail(isListed ? sym : "");
  const {
    data: xueqiuData,
    isFetching: xueqiuFetching,
    error: xueqiuError,
    isPending: xueqiuPending,
  } = useXueqiuCompany(isListed ? sym : "");
  const p = sym ? profiles[sym] || { symbol: sym } : null;

  const openEdit = () => {
    if (!sym || !p) return;
    setEditSymbol(sym);
    form.setFieldsValue({
      name: p.name || "",
      org_name: p.org_name || "",
      industry: p.industry || "",
      intro: p.intro || "",
    });
    setEditOpen(true);
  };

  const submitManual = async () => {
    setSaving(true);
    try {
      const v = await form.validateFields();
      const payload = { symbol: editSymbol };
      for (const k of ["name", "org_name", "industry", "intro"]) {
        const t = (v[k] || "").trim();
        payload[k] = t || null;
      }
      const d = await api.patchWatchlistProfileManual(payload);
      if (!d.ok) {
        message.error(d.detail || "保存失败");
        return;
      }
      onProfilesUpdate?.((prev) => ({
        ...prev,
        [editSymbol]: d.profile,
      }));
      setEditOpen(false);
      message.success("已保存");
    } catch (e) {
      if (e?.errorFields) return;
      message.error(api.getApiErrorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  if (!sym) {
    return null;
  }

  if (!isListed) {
    return (
      <Alert
        type="info"
        showIcon
        message={`请先将 ${sym} 加入自选。`}
      />
    );
  }

  const xqCompany = xueqiuData?.company || null;
  const merged = mergeCompanyProfile(p, stockDetail?.profile, xqCompany);
  const majorEvents = xueqiuData?.major_events || [];
  const xueqiuNews = xueqiuData?.news || [];
  const hasCompanyData = Boolean(merged.industry || merged.org_name || merged.intro);
  const companyErrors = (stockDetail?.partial_errors || []).filter((msg) =>
    String(msg).startsWith("公司资料")
  );
  const sectionErrors = [...new Set(Object.values(xueqiuData?.section_errors || {}).filter(Boolean))];
  const sources = xueqiuData?.sources || {};
  const authStatus = xueqiuData?.auth_status;
  const needsConnection = authStatus === "missing" || authStatus === "expired";
  const err = p.fetch_error;
  const xueqiuLoading = xueqiuPending && !hasCompanyData;
  const refreshStatus = [
    xueqiuData?.auto_refresh_enabled === true && (xueqiuData.refresh_interval_sec > 0
      ? `每 ${Math.round(xueqiuData.refresh_interval_sec / 60)} 分钟自动更新` : "自动更新已开启"),
    xueqiuData?.auto_refresh_enabled === false && "自动更新已关闭",
    xueqiuData?.fetched_at && `最近更新 ${formatXueqiuTime(xueqiuData.fetched_at)}`,
    xueqiuData?.status === "stale" && "缓存数据",
    xueqiuData && xueqiuFetching && "检查更新中…",
  ].filter(Boolean).join(" · ");

  return (
    <div style={{ marginTop: embedded ? 0 : 20 }}>
      <Spin spinning={(loading && !refreshing && !hasCompanyData) || xueqiuLoading}>
        {stockDetailError || xueqiuError ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 16 }}
            message={api.getApiErrorMessage(stockDetailError || xueqiuError)}
          />
        ) : null}
        {(!embedded || sources.company || p.manual_fields?.length > 0 || AUTH_LABELS[authStatus] || err) && (
          <Space wrap style={{ display: "flex", marginBottom: 12 }}>
            {!embedded ? <Text strong>{securityLabel(sym, { ...p, name: merged.name || p.name })}</Text> : null}
            {sources.company ? <Tag color="blue">{sources.company}</Tag> : null}
            {p.manual_fields?.length ? <Tag color="purple">含手动补充</Tag> : null}
            {AUTH_LABELS[authStatus] ? (
              <Tag color={authStatus === "connected" ? "cyan" : authStatus === "expired" ? "orange" : "default"}>
                {AUTH_LABELS[authStatus]}
              </Tag>
            ) : null}
            {needsConnection ? <RouterLink to="/setup">{authStatus === "expired" ? "更新雪球连接" : "连接雪球"}</RouterLink> : null}
            {err ? (
              <Tag color="orange" title={err}>
                东财 F10：{err.length > 24 ? `${err.slice(0, 24)}…` : err}
              </Tag>
            ) : null}
          </Space>
        )}

        {refreshStatus && <Paragraph type="secondary" style={{ marginBottom: 12, fontSize: 13 }}>
          {refreshStatus}
        </Paragraph>}

        {needsConnection && xueqiuData?.auth_message ? (
          <Paragraph type="secondary" style={{ marginBottom: 16, fontSize: 13 }}>
            {xueqiuData.auth_message}
          </Paragraph>
        ) : null}

        {sectionErrors.length ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 16 }}
            message={xueqiuData?.status === "stale" ? "部分资料更新失败" : "部分公司资料不可用"}
            description={sectionErrors.join("；")}
          />
        ) : null}

        {companyErrors.length ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 16 }}
            message="东财资料加载不完整"
            description={companyErrors.join("；")}
          />
        ) : null}

        <Space wrap style={{ display: "flex", marginBottom: 12 }}>
          {!hasCompanyData && !stockDetailLoading && !loading && !xueqiuLoading && <Text type="secondary">暂无公司资料</Text>}
          <Button size="small" icon={<EditOutlined />} onClick={openEdit}>
            {hasCompanyData ? "编辑资料" : "补充资料"}
          </Button>
          <Button
            size="small"
            type="text"
            icon={<ReloadOutlined />}
            loading={refreshing || loading || xueqiuFetching}
            onClick={onRefreshAll}
          >
            刷新资料
          </Button>
          {(stockDetailLoading || loading) && !hasCompanyData ? (
            <Text type="secondary">公司资料加载中…</Text>
          ) : null}
          {safeUrl(xueqiuData?.stock_url) ? (
            <Link href={safeUrl(xueqiuData.stock_url)} target="_blank" rel="noreferrer">
              雪球个股页
            </Link>
          ) : null}
        </Space>

        {hasCompanyData ? <>
          <div style={{ marginBottom: 8 }}>
            <Text strong>基本信息</Text>
            <SectionFreshness data={xueqiuData} field="company" />
          </div>
          <Descriptions column={1} size="small" styles={{ label: { width: 96 } }}>
            <Descriptions.Item label="行业">
              <CompanyTextBox multiline={false}>
                <Text style={{ whiteSpace: "pre-wrap" }}>{merged.industry || "—"}</Text>
              </CompanyTextBox>
            </Descriptions.Item>
            <Descriptions.Item label="企业全称">
              <CompanyTextBox multiline={false}>
                <Text style={{ whiteSpace: "pre-wrap" }}>{merged.org_name || "—"}</Text>
              </CompanyTextBox>
            </Descriptions.Item>
            <Descriptions.Item label="简介">
              <CompanyTextBox multiline>
                <Paragraph
                  style={{ margin: 0, whiteSpace: "pre-wrap" }}
                  ellipsis={{ rows: 4, expandable: true, symbol: "展开" }}
                >
                  {merged.intro || "—"}
                </Paragraph>
              </CompanyTextBox>
            </Descriptions.Item>
          </Descriptions>
        </> : null}

        {[
          { field: "major_events", title: "最近大事", items: majorEvents },
          { field: "news", title: "新闻", items: xueqiuNews },
        ].filter(({ items }) => items.length).map(({ field, title, items }) => (
          <div className="ex-xueqiu-section" key={field}>
            <Text strong>{title}</Text>
            <SectionFreshness data={xueqiuData} field={field} />
            <div className="ex-xueqiu-section-body">
              <FeedList items={items} sourceLabel={sources[field]} />
            </div>
          </div>
        ))}
      </Spin>

      <Modal
        title={`编辑资料 · ${editSymbol}`}
        open={editOpen}
        onCancel={() => setEditOpen(false)}
        onOk={submitManual}
        confirmLoading={saving}
        width={640}
        destroyOnHidden
      >
        <Paragraph type="secondary" style={{ fontSize: 13 }}>
          手动填写优先；留空恢复自动资料。
        </Paragraph>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="证券简称">
            <Input />
          </Form.Item>
          <Form.Item name="org_name" label="企业全称">
            <Input />
          </Form.Item>
          <Form.Item name="industry" label="行业">
            <Input />
          </Form.Item>
          <Form.Item name="intro" label="简介">
            <Input.TextArea rows={5} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
