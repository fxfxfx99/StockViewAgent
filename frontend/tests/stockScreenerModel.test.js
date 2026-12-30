import test from "node:test";
import assert from "node:assert/strict";
import { draft, eligibleSelection, groupRows, normalizeCodes, groupFields, hasDuplicateConditions } from "../src/stockScreenerModel.js";

test("质量红利保留四个明确条件，扫描默认手动", () => {
  const value = draft("income");
  assert.equal(value.scheduled, false);
  assert.deepEqual(value.conditions.map(c => c.field), ["profitable_3y", "cashflow", "dv_ttm", "cross_ma20"]);
  assert.deepEqual(groupFields({ dv_ttm: { label: "股息率", group: "估值", unit: "%" } })[0].options,
    [{ value: "dv_ttm", label: "股息率（%）" }]);
});
test("未确认退出和缺数据分别展示，移出股票池保留原因", () => {
  const g = groupRows({ rows: [{ symbol: "A", status: "missing" }, { symbol: "B", status: "selected" }],
    entered: ["B"], exited: ["C"] });
  assert.deepEqual(g.entered, g.selected);
  assert.equal(g.missing.length, 1);
  assert.match(g.exited[0].reasons[0], /移出/);
});
test("仅接收入选股票并限制模型请求范围", () => {
  const rows = Array.from({ length: 33 }, (_, i) => ({ symbol: String(i), status: i ? "selected" : "missing" }));
  const selected = eligibleSelection(rows, ["0", "1", ...rows.map(r => r.symbol)]);
  assert.equal(selected.length, 30);
  assert.equal(selected[0], "1");
  assert.deepEqual(normalizeCodes(["600519.sh", "600519.SS", " 000001.sz "]), ["600519.SS", "000001.SZ"]);
});

test("完全重复的条件不允许保存，同字段上下限可以组合", () => {
  const lower = { field: "pe_ttm", op: ">", value: 0 };
  assert.equal(hasDuplicateConditions([lower, { ...lower }]), true);
  assert.equal(hasDuplicateConditions([lower, { ...lower, op: "<", value: 30 }]), false);
});
