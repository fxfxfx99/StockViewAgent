import { useEffect } from "react";
import { CloseIcon } from "./Icons";
import { fullTime, formatPct, stateLabel, tone } from "../marketFeel";

export default function HistoryDialog({ open, items, loading, error, onRetry, onClose, onSelect }) {
  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="dialog-backdrop" role="presentation" onMouseDown={onClose}>
      <section className="history-dialog" role="dialog" aria-modal="true" aria-labelledby="history-title" onMouseDown={(event) => event.stopPropagation()}>
        <header>
          <h2 id="history-title">历史体感卡</h2>
          <button className="icon-button" type="button" onClick={onClose} aria-label="关闭历史">
            <CloseIcon />
          </button>
        </header>
        <div className="history-list">
          {loading ? <p className="history-empty">正在读取历史…</p> : null}
          {error ? <div className="history-empty">历史快照读取失败 <button type="button" className="quiet-button" onClick={onRetry}>重试</button></div> : null}
          {!loading && !error && items.length === 0 ? <p className="history-empty">暂无历史快照</p> : null}
          {!loading && items.map((item) => (
            <button key={item.snapshot_id} type="button" className="history-row" onClick={() => onSelect(item)}>
              <span className="history-date">{fullTime(item.as_of)} · {stateLabel(item)}</span>
              <span className="history-verdict">{item.verdict.title}</span>
              <span className="history-value">个股中位数 <b className={tone(item.breadth.median_pct)}>{formatPct(item.breadth.median_pct)}</b></span>
            </button>
          ))}
        </div>
      </section>
    </div>
  );
}
