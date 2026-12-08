"""正文抽取。

网页里正文通常只占 10%，剩下是导航、广告、推荐位。
trafilatura 不靠 CSS 选择器，而是判断"哪块文字密度高、链接少、段落长"，
所以换站点不用改代码 —— 这是选它而不是自己写解析的根本原因。

它是同步且 CPU 密集的，所以必须丢进线程池，不能阻塞事件循环。
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import trafilatura

from . import config

# 2 核机器上不要超过 2，否则几个解析任务互相抢占，反而更慢
_pool = ThreadPoolExecutor(
    max_workers=config.BODY_EXTRACT_WORKERS, thread_name_prefix="extract"
)


def extract_sync(html: str, url: str = "") -> str:
    text = trafilatura.extract(
        html,
        url=url or None,
        include_comments=False,
        include_tables=False,
        favor_precision=True,
    )
    return (text or "").strip()


async def extract_main_text(html: str, url: str = "") -> str:
    """在线程池里抽正文，不阻塞主事件循环。"""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_pool, extract_sync, html, url)


def quality_of(text: str, fallback_len: int = 0) -> str:
    """决定 content_quality 标记。

    这个标记会一路带到成本面板：如果某天 title_only 比例突然升高，
    说明抽取失效或站点改版，而不是数据变少。
    """
    if len(text) >= 200:
        return "full"
    if len(text) >= 80:
        return "partial"
    if fallback_len >= 80:
        return "rss_summary"
    return "title_only"


def shutdown() -> None:
    _pool.shutdown(wait=False)
