"""源注册表。

十一个源、两种适配器实现。新增一个 RSS 源只需要在列表里加一行，
不需要动任何管线代码 —— 这就是 SourceAdapter 契约的价值。

扩源原则（2026-12-08 探测后的结论）：
  · 只收"能拿到结构化 feed"的站点。HTML 列表页要写专用解析器，改版即失效，
    而官方博文的一手口径可以靠 `app/official.py` 的 `site:` 定向搜索兜底。
  · 不加更多中文快讯源：同一件事会被重复报道，抽取费翻倍而信息量不增。
"""

from __future__ import annotations

from .base import SourceAdapter
from .feed import FeedAdapter, ai_keyword_ok, arxiv_acceptable  # noqa: F401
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
        # ---- 2026-12-08 探测后新增：4 个纯 feed 源 ----
        FeedAdapter(
            "gblog_ai",
            "https://blog.google/technology/ai/rss/",
            needs_body=False,
            max_items=40,
            note="谷歌 AI 官方，含 DeepMind 动态（deepmind.google 直连被 TLS 阻断）",
        ),
        FeedAdapter(
            "msr",
            "https://www.microsoft.com/en-us/research/feed/",
            needs_body=False,
            max_items=30,
            note="微软研究院，研究到工程的桥，更新慢但质量高",
        ),
        FeedAdapter(
            "nvidia",
            "https://blogs.nvidia.com/feed/",
            needs_body=False,
            max_items=40,
            note="硬件与推理栈的一手信息",
        ),
        # 掘金：本地可用（20 条），但生产机房返回 200 + 2397 字节反爬页、0 条目。
        # 换浏览器 UA、强制 IPv4 都无效 —— 是 IP 级拦截，不是请求头问题。
        # 保留代码注释说明，需要时在本地或换出口 IP 的环境启用。
        # FeedAdapter(
        #     "juejin",
        #     "https://juejin.cn/rss",
        #     needs_body=True,
        #     post_filter=ai_keyword_ok,
        #     max_items=30,
        # ),
        FeedAdapter(
            "lobsters",
            "https://lobste.rs/rss",
            needs_body=True,
            note="技术社区，工程师实操讨论，与 HN 互补",
        ),
    ]
