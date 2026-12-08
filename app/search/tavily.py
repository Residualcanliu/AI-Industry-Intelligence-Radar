"""Tavily 搜索。

接口：POST https://api.tavily.com/search
认证：Authorization: Bearer <tvly-...>
返回：results[] 含 title / url / content / published_date

实测优点：英文技术内容质量好，news 模式全部带发布时间。
实测缺点：中文结果偏少（同样查询只有 2–6 条），且会混进转载站。

免费额度：每月 1000 次（用户侧确认）。适合批量回填，不适合每天高频补源。
"""

from __future__ import annotations

import os

import httpx

from .base import Hit, SearchProvider, to_iso


class TavilyProvider(SearchProvider):
    name = "tavily"

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.getenv("TAVILY_API_KEY", "")

    def search(self, query: str, count: int = 8, days: int | None = None) -> list[Hit]:
        if not self.api_key:
            raise RuntimeError("缺少 TAVILY_API_KEY")
        payload = {
            "query": query,
            "max_results": max(1, min(count, 20)),
            "search_depth": "basic",
            "include_raw_content": False,
        }
        if days:
            # 只有 news 模式支持时间窗；general 模式会忽略它
            payload["topic"] = "news"
            payload["days"] = max(1, min(int(days), 30))

        r = httpx.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"},
            json=payload,
            timeout=45,
        )
        r.raise_for_status()
        data = r.json()

        hits: list[Hit] = []
        for item in data.get("results", [])[:count]:
            hits.append(
                Hit(
                    title=(item.get("title") or "").strip(),
                    url=item.get("url") or "",
                    snippet=(item.get("content") or "")[:500],
                    published=to_iso(item.get("published_date")),
                    provider=self.name,
                    raw=item,
                )
            )
        return hits
