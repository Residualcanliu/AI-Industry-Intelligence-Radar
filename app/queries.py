"""查询层：HTTP 接口与 MCP 共用同一套取数逻辑。

为什么单独抽出来：
    之前 MCP 里写了一份 SQL，接口如果再写一份，两边的筛选口径迟早会不一致
    ——比如"窗口从哪个字段算"、"几家来源怎么数"。收成一层之后，
    MCP 和 API 的差别只剩"怎么把结果序列化"，不会再出现同一件事两个数字。

约定：
    · 列表返回轻量字段（不含时间线与原文链接的完整结构），详情才返回整卡
    · heat 在这里算，不落库——它是派生值，改了公式不用迁移数据
    · 时间窗一律按 event.last_updated 算，不用 first_seen
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

from . import cards, official, sites

WINDOWS = {"24h": 1, "3d": 3, "7d": 7, "30d": 30, "all": 3650}
SORTS = ("heat", "time", "sources")


def _cutoff(window: str) -> str:
    days = WINDOWS.get((window or "24h").lower(), 1)
    return (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")


def _dt(value: str | None) -> datetime:
    """把混杂的时间格式统一成带时区的 datetime。

    库里 last_updated 一半带 +00:00 一半不带（不同写入点用了不同格式）。
    直接按字符串比大小，遇到"时间相同但一个带时区"就会判错——
    带时区的更长，字典序更大，等于被当成"更新时间更晚"。
    这里统一解析，无时区的按 UTC 处理。
    """
    if not value:
        return datetime(1970, 1, 1, tzinfo=UTC)
    s = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=UTC)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _types_map(conn: sqlite3.Connection) -> dict[int, str]:
    """每个事件的主要类型：取成员里出现最多的 event_type。"""
    best: dict[int, tuple[str, int]] = {}
    for r in conn.execute(
        """SELECT ei.event_id, x.event_type, COUNT(*) n
           FROM event_item ei JOIN extracted x ON x.raw_id = ei.raw_id
           GROUP BY ei.event_id, x.event_type"""
    ):
        if not r["event_type"]:
            continue
        cur = best.get(r["event_id"])
        if cur is None or r["n"] > cur[1]:
            best[r["event_id"]] = (r["event_type"], r["n"])
    return {k: v[0] for k, v in best.items()}


def _search_text_map(conn: sqlite3.Connection) -> dict[int, str]:
    """每个事件的可检索文本：成员的主题 + 一句话事实 + 实体。

    为什么不能只搜标题和摘要：事件标题常用英文术语（Robotics），
    而用户会问"机器人"。实测只搜标题时"机器人"命中 0 条，
    补上成员内容后能命中。MCP 那边一直是这么做的，两边必须一致。
    """
    buckets: dict[int, list[str]] = {}
    for r in conn.execute(
        """SELECT ei.event_id, x.topic, x.key_claim, x.entities
           FROM event_item ei JOIN extracted x ON x.raw_id = ei.raw_id"""
    ):
        buckets.setdefault(r["event_id"], []).append(
            f"{r['topic'] or ''} {r['key_claim'] or ''} {r['entities'] or ''}"
        )
    return {k: " ".join(v).lower() for k, v in buckets.items()}


def _official_domains() -> list[str]:
    return [d for ds in official.OFFICIAL.values() for d in ds]


def _is_official(url: str, domains: list[str]) -> bool:
    host = sites.host_of(url)
    return any(host == d or host.endswith("." + d) for d in domains)


def _row_to_item(row, types: dict[int, str], domains: list[str], conn) -> dict:
    try:
        dis = len(json.loads(row["disagreements"] or "[]"))
    except json.JSONDecodeError:
        dis = 0
    urls = [r["url"] for r in conn.execute(
        "SELECT r.url FROM event_item ei JOIN raw_item r ON r.id = ei.raw_id WHERE ei.event_id=?",
        (row["id"],))]
    official_count = sum(1 for u in urls if _is_official(u, domains))
    heat = (row["source_count"] or 0) * 2 + min(official_count, 2) * 2 + min(dis, 3)
    return {
        "id": row["id"],
        "title": row["title"],
        "summary": row["summary"],
        "heat": heat,
        "importance": row["importance"],
        "source_count": row["source_count"],
        "official_source_count": official_count,
        "disagreement_count": dis,
        "event_type": types.get(row["id"], ""),
        "thread_key": _thread_key(conn, row["id"]),
        "first_seen": row["first_seen"],
        "last_updated": row["last_updated"],
    }


def _thread_key(conn: sqlite3.Connection, event_id: int) -> str:
    r = conn.execute(
        """SELECT x.thread_key FROM event_item ei JOIN extracted x ON x.raw_id = ei.raw_id
           WHERE ei.event_id = ? AND x.thread_key IS NOT NULL LIMIT 1""",
        (event_id,),
    ).fetchone()
    return r["thread_key"] if r else ""


def list_events(
    conn: sqlite3.Connection,
    q: str = "",
    window: str = "7d",
    event_type: str = "",
    sort: str = "heat",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    """事件列表。返回 count / page / total_pages / items。"""
    types = _types_map(conn)
    domains = _official_domains()
    cutoff = _cutoff(window)

    # 时间窗在 Python 里比，不在 SQL 里比字符串——见 _dt() 的说明
    cutoff_dt = _dt(cutoff)
    rows = [
        r for r in conn.execute(
            "SELECT id, title, summary, importance, source_count, first_seen, "
            "last_updated, disagreements FROM event"
        ).fetchall()
        if _dt(r["last_updated"]) >= cutoff_dt
    ]

    items = [_row_to_item(r, types, domains, conn) for r in rows]

    if q:
        needle = q.strip().lower()
        searchable = _search_text_map(conn)
        items = [
            it for it in items
            if needle in (it["title"] or "").lower()
            or needle in (it["summary"] or "").lower()
            or needle in (it["thread_key"] or "").lower()
            or needle in searchable.get(it["id"], "")
        ]
    if event_type:
        items = [it for it in items if it["event_type"] == event_type]

    key = {
        "heat": lambda x: (-x["heat"], x["last_updated"] or ""),
        "time": lambda x: (x["last_updated"] or ""),
        "sources": lambda x: (-x["source_count"], x["last_updated"] or ""),
    }.get(sort, lambda x: (-x["heat"], x["last_updated"] or ""))
    reverse = sort == "time"
    items.sort(key=key, reverse=reverse)

    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), 50))
    total = len(items)
    start = (page - 1) * page_size
    return {
        "count": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
        "items": items[start:start + page_size],
    }


def get_event(conn: sqlite3.Connection, event_id: int) -> dict | None:
    data = cards.card_to_dict(conn, int(event_id))
    if not data:
        return None
    types = _types_map(conn)
    data["event_type"] = types.get(int(event_id), "")
    return data


def thread_events(conn: sqlite3.Connection, thread_key: str, days: int = 30) -> dict:
    from . import threads

    keys = threads.alias_group(thread_key) or [(thread_key or "").strip().lower()]
    placeholders = ",".join("?" * len(keys))
    cutoff = (datetime.now(UTC) - timedelta(days=max(1, min(days, 365)))).isoformat(timespec="seconds")
    rows = conn.execute(
        f"""SELECT e.id, e.title, e.summary, e.source_count, e.last_updated
            FROM event e
            JOIN event_item ei ON ei.event_id = e.id
            JOIN extracted x ON x.raw_id = ei.raw_id
            WHERE x.thread_key IN ({placeholders}) AND e.last_updated >= ?
            GROUP BY e.id ORDER BY e.last_updated DESC""",
        (*keys, cutoff),
    ).fetchall()
    items = [
        {
            "id": r["id"], "title": r["title"], "summary": r["summary"],
            "source_count": r["source_count"], "last_updated": r["last_updated"],
        }
        for r in rows
    ]
    return {"thread_key": (thread_key or "").strip().lower(),
            "matched_keys": keys, "count": len(items), "items": items}


def sources(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        """SELECT source, COUNT(*) n, MAX(fetched_at) last,
                  COUNT(DISTINCT url_norm) u FROM raw_item GROUP BY source"""
    ).fetchall()
    items = [
        {
            "source": r["source"],
            "items": r["n"],
            "unique_urls": r["u"],
            "last_fetched_at": r["last"],
            "is_manual": r["source"] in ("backfill", "history"),
        }
        for r in rows
    ]
    items.sort(key=lambda x: -x["items"])
    return {"count": len(items), "items": items}


def overview(conn: sqlite3.Connection) -> dict:
    """给页面页脚与"数据更新于"用的总览。"""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    total_items = one("SELECT COUNT(*) FROM raw_item")
    total_events = one("SELECT COUNT(*) FROM event")
    total_sources = one("SELECT COUNT(*) FROM (SELECT DISTINCT url_norm FROM raw_item)")
    latest = one("SELECT MAX(last_updated) FROM event") or ""
    dis = 0
    for r in conn.execute("SELECT disagreements FROM event WHERE disagreements IS NOT NULL"):
        try:
            dis += len(json.loads(r[0]))
        except json.JSONDecodeError:
            continue
    # 站点数要用域名去重，不能用 URL 数——之前 substr 的写法算出来是 974，
    # 因为 url_norm 里不保证有 "//"，结果退化成了 URL 计数
    # 只统计"进了事件卡"的来源站点：这个数字要和前端页脚的"37 个站点"对得上。
    # 用全库 URL 算会得到 411（HN 链到几百个博客），那个数字对读者没有意义。
    hosts = {sites.host_of(r[0]) for r in conn.execute(
        "SELECT r.url FROM event_item ei JOIN raw_item r ON r.id = ei.raw_id")}
    sites_n = len({h for h in hosts if h})
    return {
        "items": total_items,
        "events": total_events,
        "unique_urls": total_sources,
        "sites": sites_n,
        "disagreements": dis,
        "data_updated_at": latest,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
