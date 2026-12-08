"""把现有的 DeepSeek Search 包成统一接口。

DeepSeek 的实现已存在于 app/deepseek_tools.py（返回 SearchHit 对象），
这里只做字段映射，不改动原模块——避免影响补源流程。
"""

from __future__ import annotations

from .base import Hit, SearchProvider, to_iso


class DeepseekProvider(SearchProvider):
    name = "deepseek"

    def search(self, query: str, count: int = 8, days: int | None = None) -> list[Hit]:
        from .. import deepseek_tools as tools

        hits = tools.search(query, count=count, note="search-provider")
        out: list[Hit] = []
        for h in hits:
            out.append(
                Hit(
                    title=getattr(h, "title", "") or "",
                    url=getattr(h, "url", "") or "",
                    snippet=(getattr(h, "summary", "") or getattr(h, "snippet", "") or "")[:500],
                    published=to_iso(getattr(h, "published", None)),
                    site=getattr(h, "site_name", "") or "",
                    provider=self.name,
                )
            )
        return out
