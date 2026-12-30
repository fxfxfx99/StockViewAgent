# A股体感卡

独立公开小站，用中证全指、全A个股中位数与涨跌分布回答：**指数和典型个股，今天差了多少？**

它与 StockViewAgent 的登录、账户、持仓和私人研究完全隔离。用户可选填自己的当日涨跌幅；该数字只在浏览器中与个股分布比较，不会提交给服务端。

## 本地开发

后端使用 Python 3.11+：

```bash
cd market-feel/backend
python -m pip install -r requirements.txt
MARKET_FEEL_ENABLE_SCHEDULER=0 python -m uvicorn app.main:app --reload --port 8012
```

前端使用 Node.js 20+：

```bash
cd market-feel/frontend
npm ci
npm run dev
```

打开 <http://127.0.0.1:5176>。Vite 会把 `/api` 转发到 `8012`。暂无快照或连接失败时，可重试或查看历史快照。

## 生产运行

```bash
cd market-feel
docker compose up --build
```

生产容器由 FastAPI 同时提供公开 API、分享链接元数据与构建后的前端，默认端口 `8012`。SQLite 数据保存在独立持久卷。

## 数据与判定

- 交易日每分钟采集；09:35 前不合成结论；午间保留 11:30 快照。
- 15:05 后连续两次稳定拉取才锁定当日收盘版本，锁定后不再覆盖。
- 主源为东方财富公开行情；主源失败时使用新浪全A行情和腾讯中证全指。公开接口没有官方 SLA，页面始终展示来源时间、覆盖率与异常提示。
- 停牌、摘牌、无有效昨收或行情缺失的证券不进入横截面统计。
- 覆盖率不足 95%、交易中行情超过 2 分钟未更新或处于 09:35 前时，结论变为“数据更新中”并关闭分享。

公开接口：

- `GET /api/v1/market-feel/latest`
- `GET /api/v1/market-feel/history?limit=30`
- `GET /api/v1/market-feel/snapshots/{snapshot_id}`
- `GET /api/v1/market-feel/snapshots/{snapshot_id}/distribution`

## 验证

```bash
cd market-feel/backend && python -m pytest -q
cd market-feel/frontend && npm test && npm run build
```

本工具只做个股横截面统计，不代表投资者账户分布，也不构成投资建议。
