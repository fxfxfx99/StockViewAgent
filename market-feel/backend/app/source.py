from __future__ import annotations

import asyncio
import math
import random
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx


SHANGHAI = ZoneInfo("Asia/Shanghai")
_A_SHARE_FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
_FIELDS = "f2,f3,f5,f12,f13,f14,f17,f18"
_HOSTS = (
    "https://push2.eastmoney.com",
    "https://82.push2.eastmoney.com",
    "https://33.push2.eastmoney.com",
)
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/122 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
    "Connection": "close",
}


class SourceError(RuntimeError):
    pass


@dataclass(slots=True)
class MarketFrame:
    trade_date: str
    source_time: datetime
    benchmark_pct: float
    returns_pct: list[float]
    expected_count: int
    source: str = "eastmoney"
    warnings: list[str] | None = None


def _number(value: Any) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class EastmoneySource:
    def __init__(self, *, timeout: float = 16.0, concurrency: int = 4) -> None:
        self.timeout = timeout
        self.concurrency = max(1, concurrency)

    async def _request(self, client: httpx.AsyncClient, path: str, params: dict[str, Any]) -> dict[str, Any]:
        errors: list[str] = []
        for attempt in range(2):
            hosts = list(_HOSTS)
            random.shuffle(hosts)
            for host in hosts:
                try:
                    response = await client.get(f"{host}{path}", params=params)
                    response.raise_for_status()
                    payload = response.json()
                    if isinstance(payload, dict) and payload.get("data") is not None:
                        return payload
                    errors.append(f"{host}: empty data")
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{host}: {exc!s}"[:240])
            if attempt == 0:
                await asyncio.sleep(0.35 + random.random() * 0.25)
        raise SourceError("；".join(errors))

    async def _page(self, client: httpx.AsyncClient, page: int, page_size: int) -> dict[str, Any]:
        payload = await self._request(
            client,
            "/api/qt/clist/get",
            {
                "pn": page,
                "pz": page_size,
                "po": 1,
                "np": 1,
                "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                "fltt": 2,
                "invt": 2,
                "fid": "f3",
                "fs": _A_SHARE_FS,
                "fields": _FIELDS,
            },
        )
        return payload.get("data") or {}

    async def _benchmark(self, client: httpx.AsyncClient) -> tuple[float, datetime]:
        payload = await self._request(
            client,
            "/api/qt/stock/get",
            {
                "secid": "1.000985",
                "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                "fltt": 2,
                "invt": 2,
                "fields": "f57,f58,f170,f86",
            },
        )
        data = payload.get("data") or {}
        pct = _number(data.get("f170"))
        if pct is None:
            raise SourceError("中证全指涨跌幅缺失")
        timestamp = _number(data.get("f86"))
        source_time = datetime.fromtimestamp(timestamp, SHANGHAI) if timestamp else datetime.now(SHANGHAI)
        return pct, source_time

    @staticmethod
    def _valid_row(row: dict[str, Any]) -> bool:
        code = str(row.get("f12") or "")
        name = str(row.get("f14") or "").strip()
        return len(code) == 6 and code.isdigit() and bool(name) and "摘牌" not in name

    @staticmethod
    def _return_value(row: dict[str, Any]) -> float | None:
        pct = _number(row.get("f3"))
        price = _number(row.get("f2"))
        previous_close = _number(row.get("f18"))
        volume = _number(row.get("f5")) or 0.0
        open_price = _number(row.get("f17")) or 0.0
        if pct is None or price is None or price <= 0 or previous_close is None or previous_close <= 0:
            return None
        if volume <= 0 and open_price <= 0:
            return None
        return pct

    async def fetch(self) -> MarketFrame:
        timeout = httpx.Timeout(self.timeout, connect=min(self.timeout, 8.0))
        limits = httpx.Limits(max_connections=max(4, self.concurrency + 1), max_keepalive_connections=0)
        async with httpx.AsyncClient(timeout=timeout, headers=_HEADERS, follow_redirects=True, limits=limits) as client:
            # This endpoint is prone to dropping simultaneous first requests. Establish
            # the page request first, then fetch the benchmark before fan-out.
            first = await self._page(client, 1, 100)
            benchmark = await self._benchmark(client)
            total = int(first.get("total") or 0)
            first_rows = first.get("diff") or []
            if total <= 0 or not first_rows:
                raise SourceError("全A行情首屏为空")
            page_size = len(first_rows)
            page_count = max(1, math.ceil(total / page_size))
            semaphore = asyncio.Semaphore(self.concurrency)

            async def fetch_page(page: int) -> list[dict[str, Any]]:
                async with semaphore:
                    data = await self._page(client, page, page_size)
                    return list(data.get("diff") or [])

            pages = await asyncio.gather(*(fetch_page(page) for page in range(2, page_count + 1)))
        all_rows = [*first_rows, *(row for page in pages for row in page)]
        unique: dict[tuple[str, str], dict[str, Any]] = {}
        for row in all_rows:
            if self._valid_row(row):
                unique[(str(row.get("f13") or ""), str(row.get("f12")))] = row
        returns = [value for row in unique.values() if (value := self._return_value(row)) is not None]
        if len(returns) < 1000:
            raise SourceError(f"有效A股行情数量异常：{len(returns)}")
        benchmark_pct, source_time = benchmark
        warnings: list[str] = []
        if len(unique) != total:
            warnings.append(f"行情源总数 {total}，规范化后 {len(unique)}")
        return MarketFrame(
            trade_date=source_time.strftime("%Y-%m-%d"),
            source_time=source_time,
            benchmark_pct=benchmark_pct,
            returns_pct=returns,
            expected_count=len(unique),
            warnings=warnings,
        )


class SinaSource:
    """Complete-market fallback for when Eastmoney rejects or rate-limits requests."""

    list_url = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
    benchmark_url = "https://qt.gtimg.cn/q=s_sh000985"

    def __init__(self, *, timeout: float = 16.0, concurrency: int = 4) -> None:
        self.timeout = timeout
        self.concurrency = max(1, concurrency)

    async def _page(self, client: httpx.AsyncClient, page: int, size: int = 100) -> list[dict[str, Any]]:
        response = await client.get(
            self.list_url,
            params={
                "page": page,
                "num": size,
                "sort": "changepercent",
                "asc": 0,
                "node": "hs_a",
                "symbol": "",
                "_s_r_a": "page",
            },
        )
        response.raise_for_status()
        payload = response.json()
        return payload if isinstance(payload, list) else []

    async def _all_rows(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        size = 100
        rows = await self._page(client, 1, size)
        if not rows:
            raise SourceError("新浪全A行情首屏为空")
        page = 2
        while len(rows) < 10_000:
            batch_pages = list(range(page, page + self.concurrency))
            batch = await asyncio.gather(*(self._page(client, number, size) for number in batch_pages))
            for values in batch:
                rows.extend(values)
            if any(len(values) < size for values in batch):
                break
            page += self.concurrency
        return rows

    async def _benchmark(self, client: httpx.AsyncClient) -> float:
        response = await client.get(
            self.benchmark_url,
            headers={"Referer": "https://stockapp.finance.qq.com/", "User-Agent": _HEADERS["User-Agent"]},
        )
        response.raise_for_status()
        text = response.content.decode("gb18030", errors="replace")
        match = re.search(r'="([^"]*)"', text)
        parts = match.group(1).split("~") if match else []
        pct = _number(parts[5]) if len(parts) > 5 else None
        if pct is None:
            raise SourceError("腾讯中证全指涨跌幅缺失")
        return pct

    async def fetch(self) -> MarketFrame:
        timeout = httpx.Timeout(self.timeout, connect=min(self.timeout, 8.0))
        headers = {"User-Agent": _HEADERS["User-Agent"], "Referer": "https://finance.sina.com.cn/"}
        limits = httpx.Limits(max_connections=self.concurrency + 1, max_keepalive_connections=2)
        async with httpx.AsyncClient(timeout=timeout, headers=headers, follow_redirects=True, limits=limits) as client:
            rows_task = asyncio.create_task(self._all_rows(client))
            benchmark_task = asyncio.create_task(self._benchmark(client))
            rows, benchmark_pct = await asyncio.gather(rows_task, benchmark_task)
        unique: dict[str, dict[str, Any]] = {}
        for row in rows:
            code = str(row.get("code") or "")
            name = str(row.get("name") or "").strip()
            if len(code) == 6 and code.isdigit() and name and "摘牌" not in name:
                unique[f"{row.get('symbol') or ''}:{code}"] = row
        returns: list[float] = []
        latest_tick = "00:00:00"
        for row in unique.values():
            pct = _number(row.get("changepercent"))
            price = _number(row.get("trade"))
            previous = _number(row.get("settlement"))
            volume = _number(row.get("volume")) or 0.0
            open_price = _number(row.get("open")) or 0.0
            if pct is not None and price and price > 0 and previous and previous > 0 and (volume > 0 or open_price > 0):
                returns.append(pct)
            tick = str(row.get("ticktime") or "")
            if tick > latest_tick:
                latest_tick = tick
        if len(returns) < 1000:
            raise SourceError(f"新浪有效A股行情数量异常：{len(returns)}")
        now = datetime.now(SHANGHAI)
        try:
            hh, mm, ss = (int(value) for value in latest_tick.split(":"))
            source_time = now.replace(hour=hh, minute=mm, second=ss, microsecond=0)
        except (TypeError, ValueError):
            source_time = now
        return MarketFrame(
            trade_date=source_time.strftime("%Y-%m-%d"),
            source_time=source_time,
            benchmark_pct=benchmark_pct,
            returns_pct=returns,
            expected_count=len(unique),
            source="sina+tencent",
            warnings=[],
        )


class CompositeSource:
    def __init__(self, sources: list[Any] | None = None) -> None:
        self.sources = sources or [EastmoneySource(), SinaSource()]

    async def fetch(self) -> MarketFrame:
        errors: list[str] = []
        for source in self.sources:
            try:
                frame = await source.fetch()
                if errors:
                    frame.warnings = [*(frame.warnings or []), f"主源失败后已降级：{'；'.join(errors)[:500]}"]
                return frame
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{source.__class__.__name__}: {exc!s}"[:500])
        raise SourceError("；".join(errors))
