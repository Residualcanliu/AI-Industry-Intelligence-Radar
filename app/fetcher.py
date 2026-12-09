"""HTTP 抓取层。

两件事必须做对，否则既伤对方站点也伤自己：
  1) 同域限流：并发上限 + 最小间隔。不是"跑得慢"，是避免被封。
  2) 重试有界：429/5xx 指数退避，最多 N 次。网络抖动不该算失败，
     但也不能无限重试把额度烧光。
"""

from __future__ import annotations

import asyncio
import random
import time
from urllib.parse import urlsplit

import httpx

from . import config


class Fetcher:
    def __init__(self) -> None:
        # local_address="0.0.0.0" 会把底层 socket 绑到 IPv4，
        # 从而跳过 AAAA 记录——机房没有 IPv6 时这是必要的（见 config.FORCE_IPV4）
        transport = (
            httpx.AsyncHTTPTransport(local_address="0.0.0.0")
            if config.FORCE_IPV4 else None
        )
        self._client = httpx.AsyncClient(
            transport=transport,
            headers={
                "User-Agent": config.USER_AGENT,
                "Accept": "*/*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
            timeout=config.HTTP_TIMEOUT,
            follow_redirects=True,
            limits=httpx.Limits(
                max_connections=16, max_keepalive_connections=8
            ),
        )
        self._sems: dict[str, asyncio.Semaphore] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_hit: dict[str, float] = {}
        self.stats = {"requests": 0, "retries": 0, "failed": 0}

    async def __aenter__(self) -> Fetcher:
        return self

    async def __aexit__(self, *exc) -> None:
        await self._client.aclose()

    async def get(self, url: str, **kwargs) -> httpx.Response:
        host = urlsplit(url).netloc
        sem = self._sems.setdefault(
            host, asyncio.Semaphore(config.PER_DOMAIN_CONCURRENCY)
        )
        lock = self._locks.setdefault(host, asyncio.Lock())

        async with sem:
            # 只在同域内串行地"排队 + 打点"，跨域完全并行
            async with lock:
                gap = config.PER_DOMAIN_MIN_INTERVAL - (
                    time.monotonic() - self._last_hit.get(host, 0.0)
                )
                if gap > 0:
                    await asyncio.sleep(gap)
                self._last_hit[host] = time.monotonic()
            return await self._request(url, **kwargs)

    async def _request(self, url: str, **kwargs) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(config.HTTP_RETRIES):
            try:
                self.stats["requests"] += 1
                resp = await self._client.get(url, **kwargs)
                if resp.status_code < 400:
                    return resp
                # 4xx 里只有 429 值得重试，其余（403/404）重试也没意义
                if resp.status_code != 429 and resp.status_code < 500:
                    return resp
                last_exc = httpx.HTTPStatusError(
                    f"HTTP {resp.status_code}", request=resp.request, response=resp
                )
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_exc = e

            if attempt < config.HTTP_RETRIES - 1:
                self.stats["retries"] += 1
                backoff = min(8.0, 0.6 * 2**attempt) + random.uniform(0, 0.3)
                await asyncio.sleep(backoff)

        self.stats["failed"] += 1
        raise last_exc or RuntimeError(f"抓取失败且无异常: {url}")
