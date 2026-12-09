"""RSS / Atom 通用适配器。

量子位、InfoQ、Solidot、HF 镜像、OpenAI Blog、arXiv 六个源结构上是同一类，
所以只写一个类，用参数区分。arXiv 的区别只是多一个"准入门槛"过滤器。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import feedparser

from .. import config
from ..fetcher import Fetcher
from ..models import FetchedItem
from ..normalize import fix_timestamp, parse_iso

# 论文准入：comment 里标注了会议，或摘要/评论里带代码链接
CONFERENCES = (
    "cvpr", "iccv", "eccv", "neurips", "icml", "iclr", "acl", "emnlp",
    "aaai", "ijcai", "siggraph", "kdd", "tpami", "mm ", "naacl",
)


def arxiv_acceptable(entry) -> bool:
    """arXiv 日均 300–500 篇，全收会把事件池退化成论文列表。

    所以只收"有代码"或"已被会议接收"的——这两个信号说明它至少
    被同行或工程界认可过。门槛用规则做，不花 LLM 一分钱。
    """
    comment = str(entry.get("arxiv_comment") or "").lower()
    summary = str(entry.get("summary") or "").lower()
    if any(c in comment for c in CONFERENCES):
        return True
    return "github.com" in summary or "github.com" in comment


class FeedAdapter:
    def __init__(
        self,
        name: str,
        url: str,
        *,
        needs_body: bool = False,
        post_filter: Callable | None = None,
        max_items: int = 200,
        note: str = "",
    ) -> None:
        self.name = name
        self.url = url
        self.needs_body = needs_body
        self.post_filter = post_filter
        self.max_items = max_items
        self.note = note

    async def fetch(
        self,
        fetcher: Fetcher,
        cursor: str | None,
        known: Callable[[str], bool] | None = None,
    ) -> tuple[list[FetchedItem], str | None]:
        resp = await fetcher.get(self.url)
        parsed = feedparser.parse(resp.content)
        if parsed.bozo and not parsed.entries:
            raise RuntimeError(f"{self.name} feed 解析失败: {parsed.get('bozo_exception')}")

        now = datetime.now(UTC)
        # 没有游标时（首灌）用时间窗兜底，防止全量 feed 把 2015 年的数据灌进来
        cutoff = parse_iso(cursor) if cursor else None
        if cutoff is None:
            cutoff = now - timedelta(days=config.FIRST_RUN_WINDOW_DAYS)

        items: list[FetchedItem] = []
        newest: datetime | None = None

        for entry in parsed.entries[: self.max_items]:
            published, ts_fixed = self._published(entry)
            if published is None:
                continue
            if newest is None or published > newest:
                newest = published
            if published <= cutoff:
                continue
            if self.post_filter and not self.post_filter(entry):
                continue

            ext_id = str(entry.get("id") or entry.get("link") or "")
            if known and ext_id and known(ext_id):
                continue

            summary = self._summary(entry)
            items.append(
                FetchedItem(
                    source=self.name,
                    external_id=ext_id,
                    title=str(entry.get("title") or "").strip(),
                    url=str(entry.get("link") or "").strip(),
                    published_at=published,
                    content=summary or None,
                    content_quality="abstract" if summary else "title_only",
                    ts_fixed=ts_fixed,
                    extra={"feed_type": "rss/atom"},
                )
            )

        # 没有新条目就不推进游标，返回 None
        new_cursor = newest.isoformat(timespec="seconds") if newest and items else None
        return items, new_cursor

    @staticmethod
    def _published(entry) -> tuple[datetime | None, bool]:
        """返回 (修正后的时间, 是否修正过)。

        时区修正在这里做，而不是等到入库时——因为游标也是拿这个时间算的。
        如果两处不一致，游标会跑到未来，接下来一段时间的新文章会被当成旧闻跳掉。
        """
        raw: datetime | None = None
        for key in ("published_parsed", "updated_parsed"):
            t = entry.get(key)
            if t:
                raw = datetime(*t[:6], tzinfo=UTC)
                break
        if raw is None:
            raw = parse_iso(entry.get("published") or entry.get("updated"))
        dt, fixed, _action = fix_timestamp(raw)
        return dt, fixed

    @staticmethod
    def _summary(entry) -> str:
        content = entry.get("content")
        if content:
            val = content[0].get("value") if isinstance(content, list) else None
            if val:
                return _strip_tags(val)
        return _strip_tags(entry.get("summary") or "")


def _strip_tags(s: str) -> str:
    import re

    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# 社区综合站（掘金这类）的 RSS 是全站推荐流，AI 内容占比不到两成。
# 直接全收的话，每条噪音都要过一次抽取（¥0.0016），一天白花一两毛。
# 用标题/摘要关键词先筛一道，纯站内工具函数，不额外请求。
_AI_HINTS = (
    "ai", "llm", "大模型", "模型", "agent", "智能体", "rag", "推理", "训练", "微调",
    "prompt", "提示词", "向量", "多模态", "开源", "gpt", "claude", "gemini", "qwen",
    "deepseek", "transformer", "diffusion", "langchain", "mcp", "embedding",
)


def ai_keyword_ok(entry) -> bool:
    blob = f"{entry.get('title', '')} {entry.get('summary', '')}".lower()
    return any(k in blob for k in _AI_HINTS)
