"""官方源专项补源。

为什么单独做一件事：
    综合搜索返回的前 8 条里，官方原文经常排不上——媒体稿多、SEO 好，
    而官方页面只有一条。但分歧判定恰恰需要一手来源做基准：
    "某数字只在一家媒体出现，官方没写"这种判断，没有官方原文根本立不住。

做法：
    主体 → 官方域名白名单 → 用 `site:域名` 限定搜索补一次。
    实测 `site:` 在 DeepSeek Search 上有效，能直接命中官方页。

成本：每个缺官方源的事件多一次搜索（¥0.005），判定与抽取照常。
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from . import sites, threads

# 主体 → 官方域名。只收确定能出原文的站，宁缺勿滥。
OFFICIAL: dict[str, tuple[str, ...]] = {
    "google": ("deepmind.google", "blog.google", "research.google"),
    "openai": ("openai.com",),
    "anthropic": ("anthropic.com",),
    "microsoft": ("microsoft.com", "azure.microsoft.com", "blogs.microsoft.com"),
    "meta": ("ai.meta.com", "about.fb.com"),
    "nvidia": ("nvidia.com", "blogs.nvidia.com"),
    "apple": ("apple.com", "machinelearning.apple.com"),
    "alibaba": ("alibaba.com", "qwen.ai"),
    "tencent": ("tencent.com", "cloud.tencent.com"),
    "baidu": ("baidu.com",),
    "deepseek": ("deepseek.com", "api-docs.deepseek.com"),
    "mistral": ("mistral.ai",),
    "huggingface": ("huggingface.co",),
    "infix": ("infix.ai",),
}


def domains_for(subject: str) -> list[str]:
    """按主体名取官方域名。

    只认"主体"而不是"事件里提到的所有实体"——实测后者会把对比对象全拉进来：
    Freehand 那条因为正文提到 OpenAI、Anthropic、DeepMind 做对比，
    一次推断了七家公司的官方域名，全是错的。
    """
    key = (subject or "").strip().lower()
    if not key:
        return []
    if key in OFFICIAL:
        return list(OFFICIAL[key])
    for alias in threads.alias_group(key):
        if alias in OFFICIAL:
            return list(OFFICIAL[alias])
    return []


def event_subject(conn: sqlite3.Connection, event_id: int) -> str:
    """取事件的主体：成员里出现次数最多的 thread_key。"""
    rows = conn.execute(
        """SELECT x.thread_key FROM event_item ei
           JOIN extracted x ON x.raw_id = ei.raw_id
           WHERE ei.event_id = ? AND x.thread_key IS NOT NULL""",
        (event_id,),
    ).fetchall()
    if not rows:
        return ""
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["thread_key"]] = counts.get(r["thread_key"], 0) + 1
    return max(counts, key=lambda k: counts[k])


def has_official(conn: sqlite3.Connection, event_id: int) -> bool:
    rows = conn.execute(
        """SELECT r.url FROM event_item ei JOIN raw_item r ON r.id = ei.raw_id
           WHERE ei.event_id = ?""",
        (event_id,),
    ).fetchall()
    all_domains = [d for ds in OFFICIAL.values() for d in ds]
    for r in rows:
        host = sites.host_of(r["url"])
        if any(host == d or host.endswith("." + d) for d in all_domains):
            return True
    return False


def backfill_official(conn: sqlite3.Connection, event_id: int, max_hits: int = 2) -> int:
    """给一个事件补官方源。返回新增条数。

    只在这个事件还没有任何官方来源时才跑，避免每次都多花一次搜索。
    """
    from . import backfill as bf
    from . import deepseek_tools as tools

    if has_official(conn, event_id):
        return 0

    ev = conn.execute(
        "SELECT title, summary FROM event WHERE id = ?", (event_id,)
    ).fetchone()
    if ev is None:
        return 0

    domains = domains_for(event_subject(conn, event_id))
    if not domains:
        return 0

    seed_text = f"{ev['title']}｜{ev['summary'] or ''}"[:600]
    added = 0
    for domain in domains[:2]:
        query = f"{ev['title']} site:{domain}"
        try:
            hits = tools.search(query, count=max_hits, note=f"official {domain}", conn=conn)
        except Exception as e:  # 搜索失败不影响主流程
            print(f"    官方源搜索失败 {domain}: {type(e).__name__}")
            continue

        for hit in hits[:max_hits]:
            if domain not in hit.url:
                continue
            exists = conn.execute(
                "SELECT 1 FROM raw_item WHERE url_norm = ? LIMIT 1",
                (bf.normalize_url(hit.url),),
            ).fetchone()
            if exists:
                continue

            try:
                rel = bf.judge_relation(seed_text, f"{hit.title}｜{hit.summary or hit.snippet}",
                                        ref_id=event_id, conn=conn)
            except Exception:
                continue
            if rel.relation != "same_event":
                continue

            body = bf._fetch_body(hit.url, conn=conn)
            if len(body) < bf.MIN_BODY:
                continue
            now = datetime.now(UTC).isoformat(timespec="seconds")
            if bf._store(conn, hit, body[: bf.MAX_STORE], "same_event", now, event_id):
                added += 1

    if added:
        conn.execute("UPDATE event SET dirty=1 WHERE id=?", (event_id,))
        conn.commit()
    return added
