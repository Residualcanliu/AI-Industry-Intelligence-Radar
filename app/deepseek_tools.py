"""DeepSeek 的两个工具接口：Search 与 Fetch。

为什么要用它们：
  Search —— 给定事件的"种子"，反查还有谁报道了同一件事。
            按次计费，��5 元 / 1000 次，约 ¥0.005 一次。
  Fetch  —— 直接返回网页正文的 Markdown。我们本地有 trafilatura，
            正常情况下不用它；只有本地抽取失败时才作为兜底，
            避免为了一篇抓不到的文章去写一个站点专用解析器。

两者都是原始 JSON API，Bearer 鉴权，与 chat 接口共用一个 key。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

import httpx

from . import config, ledger

SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
FETCH_URL = "https://api.deepseek.com/v1/tools/fetch"
COST_PER_CALL = 5.0 / 1000  # ¥5 / 1000 次成功调用


def _headers() -> dict[str, str]:
    if not config.DEEPSEEK_API_KEY:
        raise RuntimeError("缺少 DEEPSEEK_API_KEY")
    return {
        "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str
    summary: str
    site_name: str
    published: str | None
    authority: int
    score: float


def search(query: str, *, count: int = 10, note: str = "", conn=None) -> list[SearchHit]:
    """按 query 搜网页，返回结构化结果。

    注意 query 限制 1–128 个 Unicode 字符，中文一个字算一个字符，
    所以拼查询词时要做长度裁剪，否则整个请求会被 400 拒掉。
    """
    query = (query or "").strip()[:128]
    if not query:
        return []

    resp = httpx.post(
        SEARCH_URL,
        headers=_headers(),
        json={"query": query, "count": min(max(count, 1), 50)},
        timeout=45,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"search HTTP {resp.status_code}: {resp.text[:200]}")

    ledger.record(
        stage="search",
        model="deepseek-search",
        tokens_in=0,
        tokens_out=0,
        prompt=query,
        note=note or f"count={count}",
        cost_override=COST_PER_CALL,
        conn=conn,
    )

    hits: list[SearchHit] = []
    for r in resp.json().get("results", []):
        url = (r.get("url") or "").strip()
        if not url:
            continue
        hits.append(
            SearchHit(
                title=(r.get("title") or "").strip(),
                url=url,
                snippet=(r.get("snippet") or "").strip(),
                summary=(r.get("summary") or "").strip(),
                site_name=(r.get("site_name") or "").strip(),
                published=r.get("date") or None,
                authority=int(r.get("authority") or -1),
                score=float(r.get("rerank_score") or 0),
            )
        )
    return hits


def fetch_markdown(url: str, *, note: str = "", conn=None) -> str:
    """抓单页正文，返回 Markdown（失败时返回空串，不抛异常）。"""
    try:
        resp = httpx.post(
            FETCH_URL,
            headers=_headers(),
            json={"url": url},
            timeout=60,
        )
    except httpx.HTTPError:
        return ""
    if resp.status_code >= 400:
        return ""

    ledger.record(
        stage="fetch",
        model="deepseek-fetch",
        tokens_in=0,
        tokens_out=0,
        prompt=url,
        note=note,
        cost_override=COST_PER_CALL,
        conn=conn,
    )
    try:
        return (resp.json().get("content") or "").strip()
    except json.JSONDecodeError:
        return ""


def sleep_polite(seconds: float = 0.3) -> None:
    time.sleep(seconds)
