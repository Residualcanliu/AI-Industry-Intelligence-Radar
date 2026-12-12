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


def is_official_url(url: str) -> bool:
    """这个链接是否来自官方站点。"""
    from . import sites

    host = sites.host_of(url)
    return any(host == d or host.endswith("." + d)
               for ds in OFFICIAL.values() for d in ds)


# 官方源通道：这些源抓的是厂商自己发的东西
OFFICIAL_SOURCES = {"openai", "gblog_ai", "msr", "nvidia", "hf_mirror"}


def prefer_new(
    new_url: str, new_len: int, old_url: str, old_len: int,
    new_source: str = "", old_source: str = "",
) -> bool:
    """同一 URL 出现两条时，新来的该不该顶替旧的做主条目。

    为什么需要：HN 这类社区帖的链接直接指向原文，谁先入库谁就成了主条目。
    实测 GPT-6.3 Astra 的官方原文被 HN 抢先 12 秒，结果官方条目被标成 dup、
    不进抽取，库里只剩下 HN 那条 192 字的短帖，重要度判成 2 分，过不了准入线。

    判据按优先级：
      1. 官方源 > 社区源。必须按来源通道判断，不能按 URL——
         HN 帖的链接本身就是原文地址（指向 openai.com），按 URL 判两边都"官方"。
      2. 同级别比正文长度，多出 300 字以上才换（避免摘要长短的抖动）。
    """
    # 只看来源通道，不看 URL：社区帖的链接往往就是原文地址，
    # 用 URL 判会让"转载"和"原文"同时算作官方，判据失效。
    new_off = new_source in OFFICIAL_SOURCES
    old_off = old_source in OFFICIAL_SOURCES
    if new_off and not old_off:
        return True
    if old_off and not new_off:
        return False
    return new_len > old_len + 300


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
            hits = bf.search_hits(query, count=max_hits, conn=conn,
                                  note=f"official {domain}")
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
