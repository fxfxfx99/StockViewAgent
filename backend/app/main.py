import asyncio
import atexit
import logging
from contextlib import ExitStack, asynccontextmanager

from fastapi import FastAPI

from app.config import settings
from app.storage.data_portability import data_directory_lock
from app.storage.storage_bootstrap import initialize_local_storage

# Includes import-time database initialization and draining background threads,
# so an offline migration cannot race with any stage of this API process.
_api_data_lifetime = ExitStack()
_api_data_lifetime.enter_context(data_directory_lock(settings.data_dir))
atexit.register(_api_data_lifetime.close)
initialize_local_storage()
from app.middlewares.error_handler import ErrorHandlerMiddleware, register_exception_handlers
from app.middlewares.trusted_origin import TrustedOriginMiddleware
from app.routers import (
    admin,
    analysis,
    autopilot,
    auth,
    decision_signals,
    data_center,
    events,
    kline_learning,
    kline_replay,
    knowledge_cache,
    local_session,
    macro,
    merrill_clock,
    market,
    monitoring,
    earnings,
    investment_research,
    news,
    overseas_news,
    portfolio,
    quant,
    research,
    runtime,
    settings_integrations,
    settings_llm,
    stock_picker_agents,
    stock_features,
    stocks,
    transaction_agent,
    tracking,
    training,
    watchlist,
    xueqiu,
)
from app.storage import company_fundamentals_store, decision_signal_store, news_store, stock_picker_agent_store, strategy_knowledge_store, tech_media_store, users_store

logger = logging.getLogger(__name__)


async def _scheduled_screens():
    from app.services import data_collection, stock_screener

    while True:
        try:
            await data_collection.durable_call(stock_screener.run_due)
        except Exception as exc:
            logger.warning("定时选股本轮失败 type=%s", type(exc).__name__)
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.services import (
        company_updates,
        kline_insight_scheduler,
        startup_data_check,
        xueqiu_comments_scheduler,
        xueqiu_comments_service,
        event_calendar_service,
        data_collection,
    )
    from app.services import overseas_news as overseas_news_service
    from app.services import monitoring as monitoring_service
    from app.services import earnings as earnings_service
    from app.services import investment_research as investment_research_service
    from app.services import merrill_clock as merrill_clock_service
    from app.services import stock_features as stock_features_service
    from app.services import knowledge_cache_manager
    from app.storage import data_asset_manager

    scheduler_task: asyncio.Task | None = None
    screens_task = None
    startup_check_task: asyncio.Task | None = None
    company_updates_task: asyncio.Task | None = None
    comments_worker_task = asyncio.create_task(xueqiu_comments_service.worker_loop())
    comments_scheduler_task: asyncio.Task | None = None
    calendar_scheduler_task: asyncio.Task | None = None
    # This shared collector owns a database lease, including in multi-worker
    # Docker deployments where other per-process schedulers are disabled.
    overseas_news_task = (
        asyncio.create_task(overseas_news_service.scheduler_loop(), name="overseas-news")
        if settings.overseas_news_enabled else None
    )
    collection_worker_task = asyncio.create_task(data_collection.worker_loop()) if settings.enable_data_collection else None
    monitoring_task = asyncio.create_task(monitoring_service.worker_loop(), name="personal-monitoring") if settings.enable_monitoring else None
    earnings_task = asyncio.create_task(earnings_service.worker_loop(), name="earnings-reports") if settings.enable_earnings else None
    investment_research_task = asyncio.create_task(investment_research_service.worker_loop(), name="investment-research") if settings.enable_investment_research else None
    merrill_clock_task = asyncio.create_task(merrill_clock_service.worker_loop(), name="merrill-clock") if settings.enable_merrill_clock else None
    stock_features_task = asyncio.create_task(stock_features_service.worker_loop(), name="stock-features") if settings.enable_stock_features and settings.enable_scheduler else None
    knowledge_cache_task = asyncio.create_task(knowledge_cache_manager.worker_loop(), name="knowledge-cache") if settings.enable_knowledge_cache else None
    if settings.enable_research_worker:
        from app.services import local_autopilot
        local_autopilot.reconcile_all(startup=True)
    data_asset_manager.refresh_catalog_from_disk()
    if settings.enable_scheduler:
        screens_task = asyncio.create_task(_scheduled_screens(), name="stock-screener")
        # Data-center scheduling owns the calendar cadence when enabled.
        if not settings.enable_data_collection:
            calendar_scheduler_task = asyncio.create_task(event_calendar_service.scheduler_loop())
        scheduler_task = asyncio.create_task(kline_insight_scheduler.kline_insight_scheduler_loop())
        if settings.xueqiu_comments_auto_refresh_enabled:
            comments_scheduler_task = asyncio.create_task(xueqiu_comments_scheduler.scheduler_loop())
    if settings.enable_startup_data_check:
        startup_check_task = asyncio.create_task(startup_data_check.delayed_startup_data_check())
    if settings.company_auto_refresh_enabled:
        company_updates_task = asyncio.create_task(company_updates.company_updates_loop())
    try:
        yield
    finally:
        # A failed finalizer must not skip later workers that are still draining
        # paid requests or parser threads. Preserve each service's wait policy.
        tasks = (
            (scheduler_task, None, None),
            (screens_task, None, None),
            (startup_check_task, 3.0, "启动数据源检查取消超时，跳过等待以便服务快速退出"),
            (company_updates_task, 3.0, "公司资料更新取消超时，跳过等待以便服务快速退出"),
            (comments_worker_task, 3.0, "雪球评论任务取消超时，任务将在租约到期后恢复"),
            (comments_scheduler_task, 3.0, "雪球评论任务取消超时，任务将在租约到期后恢复"),
            (calendar_scheduler_task, 3.0, "雪球评论任务取消超时，任务将在租约到期后恢复"),
            (collection_worker_task, None, None),
            (overseas_news_task, 5.0, "海外新闻采集取消超时，将在租约到期后恢复"),
            (monitoring_task, None, None),
            (earnings_task, None, None),
            (investment_research_task, None, None),
            (merrill_clock_task, None, None),
            (stock_features_task, None, None),
            (knowledge_cache_task, None, None),
        )
        for task, _, _ in tasks:
            if task is not None:
                task.cancel()
        for task, timeout, timeout_message in tasks:
            if task is None:
                continue
            try:
                if timeout is None:
                    await task
                else:
                    await asyncio.wait_for(task, timeout=timeout)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                if isinstance(exc, asyncio.TimeoutError) and timeout_message:
                    logger.warning(timeout_message)
                else:
                    # Provider exceptions can contain credentials; log only
                    # the task name and exception class, never its raw text.
                    logger.warning("后台任务退出失败 task=%s type=%s", task.get_name(), type(exc).__name__)


app = FastAPI(
    title="StockViewAgent API",
    version="1.0.0",
    lifespan=lifespan,
    openapi_tags=[
        {"name": "watchlist", "description": "股票列表（`watchlist.json`、导入、行情摘要、公司资料）"},
        {"name": "macro", "description": "市场研判 · 宏观与行业（Tushare）"},
        {"name": "merrill-clock", "description": "中美美林时钟、跨资产周度历史与每周个人模型解读"},
        {"name": "economic-events", "description": "全球经济金融事件日历、监控与可追溯检索证据"},
        {"name": "data-center", "description": "本地分类文件、公共资料采集、缓存回收与恢复（管理员）"},
        {
            "name": "market",
            "description": "A股多源行情与统一缓存；日线按可配置公开源链降级并可用 Tushare/Pytdx 兜底，分钟走东财/腾讯/Baostock/Pytdx；MyTT 指标 /mytt/*",
        },
        {"name": "kline-learning", "description": "K 线学习资料与个股/大盘解读"},
        {"name": "news", "description": "多源新闻聚合与本地 SQLite 归档"},
        {"name": "analysis", "description": "新闻影响分析等"},
        {"name": "auth", "description": "登录与当前用户"},
        {"name": "admin", "description": "管理员：用户、权限、平台开关"},
        {"name": "settings", "description": "LLM 与集成配置（需登录；写入限管理员）"},
        {"name": "stocks", "description": "全市场股票搜索补全"},
        {"name": "transaction-agent", "description": "TransactionAgent 多策略交易观点（数据接口已对齐本系统）"},
        {"name": "quant", "description": "量化交易：策略制定、模板化回测、绩效报告"},
        {"name": "research", "description": "本地研究实验室：数据快照、策略版本、实验与前向模拟"},
        {"name": "tracking", "description": "个人关注判断、证据时间线、今日变化与人工复盘"},
        {"name": "decision-signals", "description": "决策信号生命周期与 5/10/20/60/120 日后验复盘"},
        {"name": "stock-picker-agents", "description": "可新增、编辑、启停和执行的用户自定义选股 Agent"},
        {"name": "xueqiu", "description": "雪球可选补充：公司信息、讨论摘要等（需 Cookie 或匿名 warm-up）"},
    ],
)

app.add_middleware(
    TrustedOriginMiddleware,
    allowed_origins=settings.cors_allowed_origins,
)
app.add_middleware(ErrorHandlerMiddleware)

news_store.init_db()
tech_media_store.init_db()
users_store.init_db()
company_fundamentals_store.init_db()
strategy_knowledge_store.init_db()
decision_signal_store.init_db()
stock_picker_agent_store.init_db()

register_exception_handlers(app)

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(watchlist.router)
app.include_router(analysis.router)
app.include_router(news.router)
app.include_router(earnings.router)
app.include_router(investment_research.router)
app.include_router(overseas_news.router)
app.include_router(market.router)
app.include_router(macro.router)
app.include_router(merrill_clock.router)
app.include_router(events.router)
app.include_router(data_center.router)
app.include_router(knowledge_cache.router)
app.include_router(kline_learning.router)
app.include_router(kline_replay.router)
app.include_router(training.router)
app.include_router(settings_llm.router)
app.include_router(settings_integrations.router)
app.include_router(stocks.router)
app.include_router(stock_features.router)
app.include_router(transaction_agent.router)
app.include_router(tracking.router)
app.include_router(monitoring.router)
app.include_router(decision_signals.router)
app.include_router(stock_picker_agents.router)
app.include_router(portfolio.router)
app.include_router(quant.router)
app.include_router(research.router)
app.include_router(runtime.router)
app.include_router(local_session.router)
app.include_router(autopilot.router)
app.include_router(xueqiu.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "StockViewAgent"}


@app.get("/api/ready")
def ready():
    """容器编排就绪探针：确认应用及用户数据库可读。"""
    from app.services import startup_data_check

    users_store.list_users()
    return {"status": "ready", "startup_data_check": startup_data_check.load_state() or None}
