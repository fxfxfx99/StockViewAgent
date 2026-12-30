import assert from "node:assert/strict";
import test from "node:test";
import { sameStockDossiers, metricLabel, stageTokens } from "../src/earningsViewModel.js";

test("filing imports only offer active individual dossiers for the exact ticker", () => {
  const valid = { target_type: "stock", target_code: "600519.SS", status: "active" };
  const others = [{ ...valid, status: "archived" }, { ...valid, target_code: "000001.SZ" },
    { ...valid, target_type: "stock_list", target_symbols: ["600519.SS"] }];
  assert.deepEqual(sameStockDossiers([...others, valid], valid.target_code), [valid]);
});

test("period comparison renders missing values, literal units, and token counts without fabricating totals", () => {
  assert.equal(metricLabel(null), "—");
  assert.equal(metricLabel({ value: 0, unit: "万元" }), "0万元");
  assert.equal(metricLabel({ value: "15.8%", unit: "%" }), "15.8%");
  assert.equal(metricLabel({ value: "-100", unit: "元" }), "-100元");
  assert.equal(stageTokens({ total_tokens: 0 }), "0 tokens");
  assert.equal(stageTokens({ completion_tokens: 70 }), "输入 — · 输出 70 tokens");
  assert.equal(stageTokens({}), "未返回用量");
});
