"""搜索层的统一契约。

为什么要有这层：补源、回填、分析脚本都要"按关键词找网页"，
但不同服务商的请求体、返回结构、计费方式完全不同。
上层只认 Hit，换服务商时只改一个文件。

计费差异（2026-12 实测）：
    deepseek  ¥0.005 / 次，无免费额度，中文英文都还行
    baidu     ¥0（每天 50 次免费），中文强，返回带发布时间
    tavily    ¥0（每月 1000 次免费），英文强，news 模式带发布时间
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class Hit:
    title: str
    url: str
    snippet: str = ""
    published: str | None = None   # ISO 8601，拿不到就 None
    site: str = ""
    provider: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def has_date(self) -> bool:
        return bool(self.published)


def to_iso(value: str | None) -> str | None:
    """把各家五花八门的时间格式统一成 ISO 8601。

    支持的输入：
        2026-12-08 09:44:06      （百度）
        Thu, 03 Dec 2026 12:00:00 GMT  （Tavily / RSS）
        2026-12-08T09:44:06+08:00      （已经是 ISO）
    解析不出来就返回 None —— 宁可不进时间线，也不要用错的时间。
    """
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).isoformat(timespec="seconds")
    except ValueError:
        pass
    from email.utils import parsedate_to_datetime

    try:
        return parsedate_to_datetime(s).astimezone(UTC).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


class SearchProvider:
    """协议：子类只需实现 search()。"""

    name = "base"

    def search(self, query: str, count: int = 8, days: int | None = None) -> list[Hit]:
        raise NotImplementedError
