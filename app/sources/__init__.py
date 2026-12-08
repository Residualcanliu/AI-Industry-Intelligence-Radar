"""源注册表。

七个源、两种适配器实现。新增一个 RSS 源只需要在列表里加一行，
不需要动任何管线代码 —— 这就是 SourceAdapter 契约的价值。
"""

from __future__ import annotations

from .base import SourceAdapter
from .feed import FeedAdapter, arxiv_acceptable
from .hn import HNAdapter

ARXIV_QUERY = (
    "http://export.arxiv.org/api/query?"
    "search_query=cat:cs.AI+OR+cat:cs.CL+OR+cat:cs.LG"
    "&sortBy=submittedDate&sortOrder=descending&max_results=200"
)


def build_adapters() -> list[SourceAdapter]:
    return [
        HNAdapter(max_items=120),
        FeedAdapter(
            "arxiv",
            ARXIV_QUERY,
            needs_body=False,  # summary 即摘要，足够抽取
            post_filter=arxiv_acceptable,
            max_items=200,
            note="只收有代码或会议标注的",
        ),
        FeedAdapter(
            "qbitai",
            "https://www.qbitai.com/feed",
            needs_body=True,
            note="中文 AI 主力源，feed 无正文",
        ),
        FeedAdapter(
            "infoq",
            "https://www.infoq.cn/feed",
            needs_body=True,
            note="工程视角，时间戳需校正",
        ),
        FeedAdapter(
            "solidot",
            "https://www.solidot.org/index.rss",
            needs_body=True,
            note="科技边界补充",
        ),
        FeedAdapter(
            "hf_mirror",
            "https://hf-mirror.com/blog/feed.xml",
            needs_body=False,
            max_items=50,
            note="全量历史 feed，靠时间窗裁剪",
        ),
        FeedAdapter(
            "openai",
            "https://openai.com/blog/rss.xml",
            needs_body=False,
            max_items=50,
            note="官方一手口径",
        ),
    ]
