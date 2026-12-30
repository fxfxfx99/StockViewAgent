# GitHub 项目选型与产品落地

[查看真实行情、年报 OCR 和大模型实测结果](LIVE_CHECK_2026-12-29.md) · [本机 OCR 安装与维护](EARNINGS_REPORTS.md#本机部署与维护)

调研日期为 2026 年 12 月 29 日。下表按产品问题分组。Star 数和许可标记来自各仓库的 GitHub 页面与[公开仓库元数据](https://docs.github.com/en/rest/repos/repos#get-a-repository)，表示查询时的快照。Star 数衡量关注度，选型还考虑现有用户流程、可验证性、A 股数据适配和部署负担。Alphalens Reloaded 是专门补充的因子研究参考。

本轮实现复用现有的 FastAPI、SQLite、NumPy、React 和行情缓存。可选对接 PP-StructureV3 的 HTTP 服务，支持导出 Promptfoo 配置。其他项目用于研究功能和方法，未复制其实现或将整个框架引入运行环境。

| 项目 | Star | GitHub 许可标记 | 采用的思路与实际入口 |
| --- | ---: | --- | --- |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) | 95,119 | Apache-2.0 | [财报季](EARNINGS_REPORTS.md)可把扫描页和疑似表格页送到自托管版面服务，保留 PDF 物理页码和解析版本 |
| [PageIndex](https://github.com/VectifyAI/PageIndex) | 41,441 | MIT | 建立报告章节和页码索引，按问题检索本地片段，展开核对原文后加入同股档案 |
| [TradingAgents](https://github.com/TauricResearch/TradingAgents) | 127,721 | Apache-2.0 | 同一批证据依次做财务、业务、反面证据审查和综合解读，用户可单独查看每一步 |
| [Dexter](https://github.com/virattt/dexter) | 28,121 | 未识别 | 对照跨期结论、数据与原文。证据不足时标明缺口，限制单次任务的模型请求次数 |
| [InStock](https://github.com/myhhub/stock) | 15,773 | Apache-2.0 | [智能选股](STOCK_SCREENER.md)保存条件，扫描自选或本地日线池，保留名单变化和每个条件的通过依据 |
| [OpenBB](https://github.com/openbq-org/OpenBB) | 77,127 | 未统一标明 | 将行情、资金、财务等数据的来源和时间与上层策略分开。沿用本项目数据适配器与账户授权 |
| [go-stock](https://github.com/ArvinLovegood/go-stock) | 8,488 | GPL-3.0 | [观点成绩单](SIGNAL_SCORECARD.md)保存判断时冻结方向和版本，再跟踪实际价格与同期基准 |
| [TrendRadar](https://github.com/sansan0/TrendRadar) | 64,926 | GPL-3.0 | [每日简报](PORTFOLIO.md)按日期、优先级和标的合并变化。监控新闻先匹配再限量，避免低频标的被全站最新消息淹没 |
| [Promptfoo](https://github.com/promptfoo/promptfoo) | 28,979 | MIT | [AI 研究质量中心](KNOWLEDGE_CACHE.md#ai-研究质量中心)固定样本、版本比较与配置导出，检查漏报、误报和引用 |
| [PyPortfolioOpt](https://github.com/PyPortfolio/PyPortfolioOpt) | 6,283 | MIT | [持仓与风险](PORTFOLIO.md)使用收益协方差估算持仓的风险贡献和股票相关性 |
| [QuantStats](https://github.com/ranaroussi/quantstats) | 8,167 | Apache-2.0 | 将波动与回撤放在同一组风险指标中。[模拟训练](KLINE_REPLAY.md)结算后还可比较跳过单次调仓的影响 |
| [Alphalens Reloaded](https://github.com/stefan-jansen/alphalens-reloaded) | 726 | Apache-2.0 | 对照当时满足与未满足选股条件的股票，分市场阶段查看后续平均涨跌幅差异 |

未识别或未统一标明表示 GitHub 元数据中没有单一可识别的许可标记。重新分发上游代码、模型权重或数据前，应单独核对对应版本的许可文件和数据使用条件。自托管服务、模型供应商和数据源的授权分别配置。

## 从本地功能开始验证

1. 在「智能选股」选择「趋势观察」，确认本地有至少 20 个交易日的可用日线并保存扫描。第一次建立名单基线。需要定时运行时，打开方案的工作日 21:30 自动扫描，保持后端与调度器运行。
2. 在「关注个股」保存一条单策略观点。在「今日变化」查看简报、待复盘判断和观点成绩单。选股的「因子有效性」和成绩单都需要真实经过观察窗口并积累行情，历史样本不会凭空产生。
3. 在「持仓与风险」先查看自选等权模拟。需要核算个人成本时再录入交易与费用。这些操作均不下单。
4. 在「新闻与财报 → 财报季」选择已披露的中文正式报告。准备同期原文后，先看近三期对照和引文，再决定是否运行深度解读。
5. 管理员可在「数据中心 → 知识与提示词」展开 AI 研究质量中心。查看样本和导出配置均无需模型调用。

## 可选服务和费用

| 服务 | 何时使用 | 未配置或数据不足时 |
| --- | --- | --- |
| PP-StructureV3 | 配置 `EARNINGS_PADDLE_URL` 后，解析时提交指定的公开财报页面 | 保留本地可读取文本，标记无法覆盖的页面 |
| Tushare Pro | 在智能选股中主动更新策略数据，需要接口对应的权限与额度 | 可继续使用本地行情条件，缺失的财务和资金证据单列 |
| 当前账户的模型 | 主动发起跨期解读、选股 Agent 复核或固定样本评测 | 本地浏览、扫描和交易记录可继续使用 |
| Promptfoo CLI | 在本应用之外使用导出的配置独立评测 | 内置质量中心不依赖 CLI |

跨期解读需要至少两期可读正文，未命中缓存时最多发起四次请求。固定样本评测每批最多六次，单独计算每日额度。选股 Agent 每次最多接收 30 只入选股。已有后台任务仍遵循各自的开关和调用设置。
