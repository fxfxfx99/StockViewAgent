# A股体感卡后端

独立 FastAPI 服务，聚合全 A 股横截面涨跌分布与中证全指，输出可公开分享的不可变快照。构建 `../frontend` 后，服务也会直接提供前端与 `/s/{snapshot_id}` 分享页。

```bash
cd market-feel/backend
python -m uvicorn app.main:app --reload --port 8012
```

环境变量：

- `MARKET_FEEL_DB_PATH`：SQLite 路径，默认 `market-feel/backend/data/market_feel.sqlite3`
- `MARKET_FEEL_ENABLE_SCHEDULER`：是否启用交易时段分钟采集，默认 `1`
- `MARKET_FEEL_CORS_ORIGINS`：逗号分隔的前端来源，默认本机 Vite 地址

公开接口：

- `GET /api/v1/market-feel/latest`
- `GET /api/v1/market-feel/history?limit=30`
- `GET /api/v1/market-feel/snapshots/{snapshot_id}`
- `GET /api/v1/market-feel/snapshots/{snapshot_id}/distribution`
- `GET /healthz`

数据库没有快照时，最新快照接口返回 HTTP 404，历史列表为空。
