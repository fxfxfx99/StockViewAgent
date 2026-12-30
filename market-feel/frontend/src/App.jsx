import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchDistribution, fetchHistory, fetchSnapshot } from "./api";
import {
  calculateMidrank,
  formatCount,
  formatPct,
  fullTime,
  readReturnFromHash,
  snapshotIdFromPath,
  snapshotNotice,
  stateLabel,
  tone,
  writeReturnToHash,
} from "./marketFeel";
import { createShareCard, deliverShare } from "./shareCard";
import DistributionChart from "./components/DistributionChart";
import HistoryDialog from "./components/HistoryDialog";
import { ClockIcon, InfoIcon, ShareIcon } from "./components/Icons";
import SharePreview from "./components/SharePreview";

function Metric({ label, value, toneClass, note }) {
  return (
    <div className="metric">
      <span className="metric-label">{label}</span>
      <strong className={toneClass || ""}>{value}</strong>
      {note ? <small>{note}</small> : null}
    </div>
  );
}

function SnapshotStatus({ snapshot }) {
  const message = snapshotNotice(snapshot);
  if (!message) return null;
  return (
    <div className="status-banner" role="status">
      <InfoIcon />
      <span>{message}</span>
    </div>
  );
}

export default function App() {
  const [snapshot, setSnapshot] = useState(null);
  const [distribution, setDistribution] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [userReturn, setUserReturn] = useState(readReturnFromHash);
  const [shareStatus, setShareStatus] = useState("");
  const [sharing, setSharing] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const [historyItems, setHistoryItems] = useState([]);
  const [fixedSnapshot, setFixedSnapshot] = useState(() => Boolean(snapshotIdFromPath()));

  const requestId = useRef(0);
  const load = useCallback(async (snapshotId = null, quiet = false) => {
    const id = ++requestId.current;
    if (!quiet) {
      setLoading(true);
      setSnapshot(null);
      setShareStatus("");
    }
    try {
      const [next, values] = snapshotId
        ? await Promise.all([fetchSnapshot(snapshotId), fetchDistribution(snapshotId)])
        : [await fetchSnapshot(), null];
      if (id !== requestId.current) return;
      const samples = values ?? (next ? await fetchDistribution(next.snapshot_id) : []);
      if (id !== requestId.current) return;
      if (!next || !samples.length || samples.length !== next.breadth.valid_count) {
        setSnapshot(null);
        setLoadError(!next ? (snapshotId ? "未找到该快照" : "暂无行情快照") : "涨跌分布不完整");
        return;
      }
      setSnapshot(next);
      setDistribution(samples);
      setLoadError("");
    } catch {
      if (id !== requestId.current) return;
      setSnapshot(null);
      setLoadError("行情读取失败");
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const readLocation = () => {
      const id = snapshotIdFromPath();
      setFixedSnapshot(Boolean(id));
      setUserReturn(readReturnFromHash());
      load(id);
    };
    readLocation();
    window.addEventListener("popstate", readLocation);
    return () => {
      requestId.current += 1;
      window.removeEventListener("popstate", readLocation);
    };
  }, [load]);

  useEffect(() => {
    if (fixedSnapshot) return undefined;
    const refresh = () => {
      if (document.visibilityState === "visible") load(null, true);
    };
    const interval = window.setInterval(refresh, 60_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [fixedSnapshot, load]);

  const numericReturn = Number(userReturn);
  const validReturn = userReturn !== "" && Number.isFinite(numericReturn) && numericReturn >= -100 && numericReturn <= 100;
  const percentile = useMemo(
    () => (validReturn ? calculateMidrank(distribution, numericReturn) : null),
    [distribution, numericReturn, validReturn],
  );

  useEffect(() => {
    writeReturnToHash(validReturn ? numericReturn : null);
  }, [numericReturn, validReturn]);

  const openHistory = useCallback(async () => {
    setHistoryOpen(true);
    setHistoryError(false);
    setHistoryLoading(true);
    try {
      setHistoryItems(await fetchHistory());
    } catch {
      setHistoryItems([]);
      setHistoryError(true);
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  const selectHistory = useCallback(async (item) => {
    setHistoryOpen(false);
    setFixedSnapshot(true);
    window.history.pushState(null, "", `/s/${item.snapshot_id}${window.location.hash}`);
    await load(item.snapshot_id);
  }, [load]);

  const share = useCallback(async (personal) => {
    if (!snapshot?.data_quality.share_allowed || sharing) return;
    setSharing(true);
    setShareStatus("");
    try {
      const blob = await createShareCard({
        snapshot,
        userReturn: personal && validReturn ? numericReturn : null,
        percentile: personal && validReturn ? percentile : null,
      });
      const message = await deliverShare({
        snapshot,
        blob,
        userReturn: personal && validReturn ? numericReturn : null,
      });
      setShareStatus(message);
    } catch (error) {
      setShareStatus(error instanceof Error ? error.message : "分享失败，请稍后重试");
    } finally {
      setSharing(false);
    }
  }, [numericReturn, percentile, sharing, snapshot, validReturn]);

  const shareDisabled = !snapshot?.data_quality.share_allowed || sharing;
  const latest = () => {
    setFixedSnapshot(false);
    window.history.pushState(null, "", `/${window.location.hash}`);
    load();
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <button
          type="button"
          className="brand-button"
          onClick={latest}
          aria-label="返回最新体感卡"
        >A股体感卡</button>
        <div className="topbar-time">{snapshot && <>{fullTime(snapshot.as_of)} · {stateLabel(snapshot)}</>}</div>
        <nav className="topbar-actions" aria-label="页面操作">
          <button type="button" className="quiet-button" onClick={openHistory}><ClockIcon />历史</button>
          {snapshot?.data_quality.share_allowed && <button type="button" className="share-button" disabled={shareDisabled} onClick={() => share(false)}>
            <ShareIcon />{sharing ? "生成中" : "分享"}
          </button>}
        </nav>
      </header>

      {!snapshot ? (
        <main className="empty-market" aria-busy={loading}>
          <h1 role="status">{loading ? "正在读取行情…" : loadError}</h1>
          {!loading && <div className="topbar-actions">
            <button type="button" className="generate-button" onClick={() => load(snapshotIdFromPath())}>重试</button>
            {fixedSnapshot && <button type="button" className="quiet-button" onClick={latest}>查看最新行情</button>}
          </div>}
        </main>
      ) : <main className="main-layout">
        <div className="content-column">
          <SnapshotStatus snapshot={snapshot} />
          <section className="verdict-section" aria-labelledby="verdict-title">
            <h1 id="verdict-title">{snapshot.verdict.code === "data_pending" ? "涨跌概况" : snapshot.verdict.title}</h1>
            <p className="verdict-evidence">
              {snapshot.gap_pp === 0 ? "指数与个股中位数持平" :
                <>指数比个股中位数{snapshot.gap_pp > 0 ? "高" : "低"} <b>{Math.abs(snapshot.gap_pp).toFixed(2)}</b> 个百分点</>}
            </p>
          </section>

          <section className="metric-strip" aria-label="核心证据">
            <Metric label={snapshot.benchmark.name} value={formatPct(snapshot.benchmark.pct)} toneClass={tone(snapshot.benchmark.pct)} />
            <Metric label="个股中位数" value={formatPct(snapshot.breadth.median_pct)} toneClass={tone(snapshot.breadth.median_pct)} />
            <Metric label="上涨占比" value={`${(snapshot.breadth.up_ratio * 100).toFixed(0)}%`} />
            <Metric label="有效样本" value={formatCount(snapshot.breadth.valid_count)} note={`覆盖 ${(snapshot.breadth.coverage * 100).toFixed(1)}%`} />
          </section>

          <DistributionChart snapshot={snapshot} distribution={distribution} />

          <footer className="data-footer">
            <span>上涨 <b className="up">{formatCount(snapshot.breadth.up_count)}</b> · 下跌 <b className="down">{formatCount(snapshot.breadth.down_count)}</b> · 平盘 {formatCount(snapshot.breadth.flat_count)}</span>
            {fullTime(snapshot.data_quality.source_time) !== fullTime(snapshot.as_of) &&
              <span>数据截至 {fullTime(snapshot.data_quality.source_time)}</span>}
            <details>
              <summary>查看计算方法</summary>
              <div className="method-copy">
                <p>中位数和上涨占比仅统计可交易 A 股，排除停牌、无有效昨收和行情缺失的证券。</p>
                <p>个人分位仅按当日收益率与个股涨跌幅比较，不读取持仓或金额。统计结果不构成投资建议。</p>
              </div>
            </details>
          </footer>
          {shareStatus ? <div className="share-toast" role="status">{shareStatus}</div> : null}
        </div>

        <aside className="personalizer">
          <div className="personal-input-group">
            <label id="personal-title" htmlFor="daily-return">我的当日收益率</label>
            <div className={`return-input ${validReturn || !userReturn ? "" : "invalid"}`}>
              <input
                id="daily-return"
                type="number"
                inputMode="decimal"
                min="-100"
                max="100"
                step="0.01"
                value={userReturn}
                onChange={(event) => setUserReturn(event.target.value)}
                aria-describedby="return-note"
              />
              <span>%</span>
            </div>
          </div>
          <div className="personal-result" aria-live="polite">
            <span>全 A 个股分位</span>
            <strong>{percentile === null ? "—" : <>第 {Math.round(percentile)} 分位</>}</strong>
            <small id="return-note">{userReturn && !validReturn ? "收益率范围为 −100% 至 100%" : "仅与个股比较，不代表账户排名"}</small>
          </div>
          {snapshot.data_quality.share_allowed && validReturn && <button type="button" className="generate-button" disabled={shareDisabled} onClick={() => share(true)}>
            分享个人体感卡
          </button>}
          {snapshot.data_quality.share_allowed && <details>
            <summary>分享预览</summary>
            <SharePreview snapshot={snapshot} userReturn={validReturn ? numericReturn : null} percentile={percentile} />
          </details>}
        </aside>
      </main>}
      <HistoryDialog
        open={historyOpen}
        items={historyItems}
        loading={historyLoading}
        error={historyError}
        onRetry={openHistory}
        onClose={() => setHistoryOpen(false)}
        onSelect={selectHistory}
      />
    </div>
  );
}
