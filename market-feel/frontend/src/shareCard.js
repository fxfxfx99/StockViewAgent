import { formatCount, formatPct, publicShareText, sharePath, stateLabel } from "./marketFeel";

const WIDTH = 1200;
const HEIGHT = 1600;
const COLORS = {
  ink: "#0b0b0a",
  muted: "#63666c",
  line: "#d9dde2",
  red: "#d8241f",
  green: "#07874a",
  white: "#ffffff",
};

function font(size, weight = 400, family = "PingFang SC, Microsoft YaHei, sans-serif") {
  return `${weight} ${size}px ${family}`;
}

function drawText(ctx, text, x, y, options = {}) {
  ctx.save();
  ctx.font = font(options.size || 34, options.weight || 400, options.family);
  ctx.fillStyle = options.color || COLORS.ink;
  ctx.textAlign = options.align || "left";
  ctx.textBaseline = options.baseline || "alphabetic";
  ctx.fillText(text, x, y);
  ctx.restore();
}

function drawDistribution(ctx, snapshot) {
  const buckets = snapshot.breadth.histogram || [];
  const max = Math.max(1, ...buckets.map((bucket) => bucket.count));
  const x = 80;
  const y = 890;
  const width = 1040;
  const height = 230;
  const gap = 8;
  const barWidth = Math.max(5, width / Math.max(1, buckets.length) - gap);
  drawText(ctx, "全A个股涨跌分布", x, y - 62, { size: 42, weight: 700 });
  ctx.strokeStyle = COLORS.line;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(x, y + height);
  ctx.lineTo(x + width, y + height);
  ctx.stroke();
  buckets.forEach((bucket, index) => {
    const barHeight = (bucket.count / max) * (height - 20);
    const midpoint = bucket.lower_pct == null ? -6 : bucket.upper_pct == null ? 6 : (bucket.lower_pct + bucket.upper_pct) / 2;
    ctx.fillStyle = midpoint < 0 ? COLORS.green : midpoint > 0 ? COLORS.red : "#b9bdc2";
    ctx.fillRect(x + index * (width / buckets.length) + gap / 2, y + height - barHeight, barWidth, barHeight);
  });
  drawText(ctx, "下跌", x, y + height + 46, { size: 25, weight: 600, color: COLORS.green });
  drawText(ctx, "上涨", x + width, y + height + 46, { size: 25, weight: 600, color: COLORS.red, align: "right" });
  drawText(ctx, `中位数 ${formatPct(snapshot.breadth.median_pct, false)} · 中间50% ${formatPct(snapshot.breadth.p25_pct, false)} 至 ${formatPct(snapshot.breadth.p75_pct, false)}`, x + width / 2, y + height + 90, { size: 24, color: COLORS.muted, align: "center" });
}

export async function createShareCard({ snapshot, userReturn = null, percentile = null }) {
  await document.fonts?.ready;
  const canvas = document.createElement("canvas");
  canvas.width = WIDTH;
  canvas.height = HEIGHT;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = COLORS.white;
  ctx.fillRect(0, 0, WIDTH, HEIGHT);

  drawText(ctx, "A股体感卡", 72, 104, { size: 54, weight: 700 });
  drawText(ctx, `${snapshot.trade_date} · ${stateLabel(snapshot)}`, WIDTH - 72, 102, { size: 27, color: COLORS.muted, align: "right" });
  ctx.strokeStyle = COLORS.line;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(72, 140);
  ctx.lineTo(WIDTH - 72, 140);
  ctx.stroke();

  drawText(ctx, snapshot.verdict.title, 72, 300, { size: 76, weight: 700 });
  drawText(ctx, `指数与个股中位数相差 ${Math.abs(snapshot.gap_pp).toFixed(2)} 个百分点`, 74, 420, { size: 29, color: COLORS.muted });

  const metrics = [
    [snapshot.benchmark.name, formatPct(snapshot.benchmark.pct), snapshot.benchmark.pct >= 0 ? COLORS.red : COLORS.green],
    ["个股中位数", formatPct(snapshot.breadth.median_pct), snapshot.breadth.median_pct >= 0 ? COLORS.red : COLORS.green],
    ["上涨占比", `${(snapshot.breadth.up_ratio * 100).toFixed(0)}%`, COLORS.ink],
    ["有效样本", formatCount(snapshot.breadth.valid_count), COLORS.ink],
  ];
  metrics.forEach(([label, value, color], index) => {
    const cellWidth = 264;
    const x = 72 + index * cellWidth;
    drawText(ctx, label, x, 520, { size: 25, color: COLORS.muted });
    drawText(ctx, value, x, 600, { size: 53, weight: 700, color });
    if (index < metrics.length - 1) {
      ctx.strokeStyle = COLORS.line;
      ctx.beginPath();
      ctx.moveTo(x + cellWidth - 24, 492);
      ctx.lineTo(x + cellWidth - 24, 618);
      ctx.stroke();
    }
  });

  drawDistribution(ctx, snapshot);

  if (Number.isFinite(userReturn) && Number.isFinite(percentile)) {
    drawText(ctx, "我的当日收益率", 98, 1362, { size: 28, color: COLORS.muted });
    drawText(ctx, formatPct(userReturn), 98, 1440, { size: 64, weight: 700, color: userReturn >= 0 ? COLORS.red : COLORS.green });
    drawText(ctx, "全 A 个股分位", 480, 1362, { size: 28, color: COLORS.muted });
    drawText(ctx, `第 ${Math.round(percentile)} 分位`, 480, 1436, { size: 58, weight: 700 });
  } else {
    drawText(ctx, snapshot.verdict.reason, 96, 1380, { size: 30, color: COLORS.ink });
    drawText(ctx, `上涨 ${formatCount(snapshot.breadth.up_count)} · 下跌 ${formatCount(snapshot.breadth.down_count)} · 平盘 ${formatCount(snapshot.breadth.flat_count)}`, 96, 1435, { size: 25, color: COLORS.muted });
  }
  drawText(ctx, "仅为个股横截面统计，不代表投资者账户分布，不构成投资建议。", 72, 1544, { size: 22, color: COLORS.muted });

  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("分享图生成失败"))), "image/png", 0.96);
  });
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function deliverShare({ snapshot, blob, userReturn = null }) {
  const url = sharePath(snapshot, userReturn);
  const text = publicShareText(snapshot);
  const file = new File([blob], `a-share-market-feel-${snapshot.snapshot_id}.png`, { type: "image/png" });
  if (navigator.share && navigator.canShare?.({ files: [file] })) {
    try {
      await navigator.share({ title: "A股体感卡", text, url, files: [file] });
      return "已打开系统分享";
    } catch (error) {
      if (error?.name === "AbortError") return "已取消分享";
    }
  }
  try {
    await navigator.clipboard.writeText(`${text}\n${url}`);
  } catch {
    downloadBlob(blob, file.name);
    return "分享图已下载，未能复制链接";
  }
  downloadBlob(blob, file.name);
  return "分享图已下载，链接已复制";
}
