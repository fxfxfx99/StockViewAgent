export const templates = {
  trend: { name: "趋势观察", conditions: [{ field: "above_ma20", op: "=", value: 1 }] },
  income: {
    name: "质量红利",
    conditions: [
      { field: "profitable_3y", op: "=", value: 1 },
      { field: "cashflow", op: ">", value: 0 },
      { field: "dv_ttm", op: ">", value: 3 },
      { field: "cross_ma20", op: "=", value: 1 },
    ],
  },
  flow: {
    name: "量价与资金",
    conditions: [
      { field: "change_5d", op: ">", value: 0 },
      { field: "flow_5d", op: ">", value: 0 },
    ],
  },
};

export function draft(key = "trend") {
  return { ...templates[key], pool: "watchlist", mode: "all", scheduled: false };
}

export function groupFields(fields) {
  const groups = new Map();
  for (const [value, meta] of Object.entries(fields)) {
    if (!groups.has(meta.group)) groups.set(meta.group, []);
    groups.get(meta.group).push({ label: meta.label + (meta.unit ? "（" + meta.unit + "）" : ""), value });
  }
  return [...groups].map(([label, options]) => ({ label, options }));
}

export function groupRows(result) {
  const rows = result?.rows || [];
  const bySymbol = new Map(rows.map(row => [row.symbol, row]));
  const entered = new Set(result?.entered);
  return {
    all: rows,
    selected: rows.filter(row => row.status === "selected"),
    entered: rows.filter(row => entered.has(row.symbol)),
    exited: (result?.exited || []).map(symbol => bySymbol.get(symbol) || {
      symbol, status: "excluded", reasons: ["已移出本次股票池"],
    }),
    missing: rows.filter(row => row.status === "missing"),
  };
}

export function eligibleSelection(rows, symbols) {
  const eligible = new Set(rows.filter(row => row.status === "selected").map(row => row.symbol));
  return [...new Set(symbols)].filter(symbol => eligible.has(symbol)).slice(0, 30);
}

export function normalizeCodes(codes) {
  return [...new Set(codes.map(s => s.trim().toUpperCase().replace(/\.SH$/, ".SS")))];
}

export function hasDuplicateConditions(conditions) {
  return new Set(conditions.map(({ field, op, value }) => JSON.stringify([field, op, value]))).size !== conditions.length;
}
