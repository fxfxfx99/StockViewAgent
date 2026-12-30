export function scoreValue(value, unit = "%", signed = true) {
  if (!Number.isFinite(value)) return "—";
  return (signed && value > 0 ? "+" : "") + value.toFixed(2) + unit;
}

const reasons = { historical: "历史回看", neutral: "中性", duplicate: "同股同策略同日重复保存", shorter: "观察期较短" };

export function excludedText(counts = {}) {
  return Object.entries(reasons).filter(([key]) => counts[key] > 0)
    .map(([key, name]) => name + " " + counts[key] + " 条").join(" · ");
}
