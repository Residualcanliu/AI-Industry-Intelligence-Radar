"""Hacker News 适配器。

**用榜单，不用最新流。** D3 实测数据把这个选择钉死了：

    newstories   中位 score = 1     ← 刚发布，热度信号为零
    topstories   中位 score = 162
    beststories  中位 score = 513

抓 newstories 得到的 120 条里 61% 与 AI 无关，而且 score 无法区分好坏
（score 0-2 的平均相关度 0.26，score 50+ 也只有 0.28）。

榜单本身是社区已经做过的一轮筛选——等于免费的一级过滤。
所以取 topstories，把"上榜"当作热度信号，不再额外用 score 判断。

游标策略：榜单顺序不是时间序，没有单调水位。改用 `known` 钩子在
**请求详情之前**跳过已入库条目，这样日常增量只有几条新详情请求。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Callable

from .. import config
from ..fetcher import Fetcher
from ..models import FetchedItem
from ..normalize import fix_timestamp, from_unix

BASE = "https://hacker-news.firebaseio.com/v0"


class HNAdapter:
    name = "hn"
    needs_body = False  # 外链正文不在 HN，翻倍请求换不来多少信息

    def __init__(self, max_items: int = 80) -> None:
        self.max_items = max_items

    async def fetch(
        self,
        fetcher: Fetcher,
        cursor: str | None,
        known: Callable[[str], bool] | None = None,
    ) -> tuple[list[FetchedItem], str | None]:
        resp = await fetcher.get(f"{BASE}/topstories.json")
        ids: list[int] = resp.json()[: self.max_items]
        if not ids:
            return [], None

        pending = [i for i in ids if not (known and known(str(i)))]
        if not pending:
            return [], None

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=config.FIRST_RUN_WINDOW_DAYS)
        sem = asyncio.Semaphore(config.PER_DOMAIN_CONCURRENCY)

        async def one(item_id: int) -> FetchedItem | None:
            async with sem:
                try:
                    r = await fetcher.get(f"{BASE}/item/{item_id}.json")
                except Exception:  # 单条失败不该拖垮整批
                    return None
            d = r.json() or {}
            if d.get("type") != "story" or d.get("deleted") or d.get("dead"):
                return None
            published = from_unix(d.get("time"))
            if published is None:
                return None
            published, ts_fixed, _action = fix_timestamp(published)
            if published is None or published < cutoff:
                return None

            text = (d.get("text") or "").strip()
            return FetchedItem(
                source=self.name,
                external_id=str(item_id),
                title=(d.get("title") or "").strip(),
                url=d.get("url") or f"https://news.ycombinator.com/item?id={item_id}",
                published_at=published,
                content=text or None,
                content_quality="full" if len(text) >= 200 else "title_only",
                ts_fixed=ts_fixed,
                extra={
                    "score": d.get("score", 0),
                    "comments": d.get("descendants", 0),
                    "by": d.get("by"),
                    "self_post": not d.get("url"),
                    "list": "topstories",
                },
            )

        results = await asyncio.gather(*(one(i) for i in pending))
        items = [r for r in results if r is not None]
        return items, None
