"""百度千帆 AI 搜索。

接口：POST https://qianfan.baidubce.com/v2/ai_search
认证：Authorization: Bearer <bce-v3/...>
返回：references[] 含 url / title / date / content

实测优点：中文覆盖好，几乎每条都带发布时间（`date` 字段精确到秒）。
实测缺点：结果里 baijiahao、知乎专栏等自媒体占比高，需要靠后续判定筛。

免费额度：每天 50 次（用户侧确认）。50 次够日常补源，不够大批量回填。
"""

from __future__ import annotations

import os

import httpx

from .base import Hit, SearchProvider, to_iso


class BaiduProvider(SearchProvider):
    name = "baidu"

    def __init__(self, api_key: str | None = None, base: str | None = None):
        self.api_key = api_key or os.getenv("BAIDU_API_KEY", "")
        self.base = (base or os.getenv("BAIDU_BASE", "https://qianfan.baidubce.com/v2")).rstrip("/")

    def search(self, query: str, count: int = 8, days: int | None = None) -> list[Hit]:
        if not self.api_key:
            raise RuntimeError("缺少 BAIDU_API_KEY")
        # 百度没有 days 参数，时间范围靠上层过滤；这里只控制条数
        payload = {
            "messages": [{"role": "user", "content": query}],
            "resource_type_filter": [{"type": "web", "top_k": max(1, min(count, 20))}],
        }
        r = httpx.post(
            f"{self.base}/ai_search",
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"},
            json=payload,
            timeout=40,
        )
        r.raise_for_status()
        data = r.json()

        hits: list[Hit] = []
        for item in data.get("references", [])[:count]:
            hits.append(
                Hit(
                    title=(item.get("title") or "").strip(),
                    url=item.get("url") or "",
                    snippet=(item.get("content") or "")[:500],
                    published=to_iso(item.get("date")),
                    site=item.get("site_name") or "",
                    provider=self.name,
                    raw=item,
                )
            )
        return hits
