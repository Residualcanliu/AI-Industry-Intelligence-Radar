"""MCP 服务器：把事件库以标准协议暴露给 AI 客户端。

三个工具，全部只读：
    search_events  按关键词与时间窗检索，返回轻量列表
    get_event      取一张完整事件卡（时间线 / 多源 / 分歧）
    get_thread     某个主体最近的事件序列

设计约束（与 docs/MCP-SKILL-BOUNDARY.md 一致）：
  · 工具描述只写"何时该调、返回多大、查不到怎么办"，不写日报格式
  · 数据库以只读方式打开，调用方无法改库
  · 查不到返回空数组而不是抛异常，模型可以继续对话

为什么不把"先搜后取"写在这里：那是省 token 的调用策略，属于 Skill 层。
这里只在 instructions 里提一句，让模型知道有这个更省的路径。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from app import cards, config, threads

server = MCPServer(
    name="ai-industry-intelligence-radar",
    instructions=(
        "AI 行业事件库。回答'最近 AI 圈发生了什么'这类问题时，"
        "先用 search_events 拿候选（每条约 100 token），再对重要事件调 get_event 取详情。"
        "数据每天更新一次，最新事件可能滞后数小时；如果查不到，如实说明没有，不要编造。"
    ),
)

_DB_ERROR = (
    "事件库不可用：找不到数据库文件。请先运行采集管线（python scripts/daily.py）生成数据。"
)


def _connect() -> sqlite3.Connection | None:
    """只读打开数据库。路径不存在时返回 None，由调用方给出可读提示。"""
    path = Path(config.DB_PATH)
    if not path.exists():
        return None
    uri = f"file:{path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _cutoff(window: str) -> str:
    """把 24h / 3d / 7d / 30d 转成 ISO 时间戳。无法识别时按 24 小时算。"""
    w = (window or "24h").strip().lower()
    unit = w[-1:] if w else "h"
    try:
        n = int(w[:-1] or 1)
    except ValueError:
        n, unit = 24, "h"
    delta = {
        "h": timedelta(hours=n),
        "d": timedelta(days=n),
        "w": timedelta(weeks=n),
    }.get(unit, timedelta(hours=n))
    return (datetime.now(UTC) - delta).isoformat(timespec="seconds")


def _tokens(query: str) -> list[str]:
    q = (query or "").strip()
    if not q:
        return []
    # 中英文都按空白切；中文长句不去词，直接用整段做模糊匹配
    return [t for t in q.replace("，", " ").replace(",", " ").split() if t][:6]


@server.tool(
    description=(
        "按关键词与时间窗检索 AI 行业事件。返回轻量列表（标题、一句话事实、重要度、"
        "来源数、分歧数），不含正文。用户问'最近发生了什么'时先用它拿候选；"
        "要读某件事的细节再用 get_event。query 留空表示不筛关键词。"
        "查不到时 count 为 0。"
    ),
    structured_output=False,
)
def search_events(query: str = "", window: str = "24h", limit: int = 10) -> dict:
    conn = _connect()
    if conn is None:
        return {"error": _DB_ERROR, "events": []}

    try:
        limit = max(1, min(int(limit or 10), 50))
        # thread_key 存在 extracted 表上，event 表没有这一列。
        # 用 CTE 先把它取出来，后面才能既用于过滤又用于返回。
        sql = """
            WITH ev AS (
                SELECT e.id, e.title, e.summary, e.importance, e.source_count,
                       e.last_updated, e.disagreements,
                       (SELECT x.thread_key FROM event_item ei
                          JOIN extracted x ON x.raw_id = ei.raw_id
                         WHERE ei.event_id = e.id AND x.thread_key IS NOT NULL
                         LIMIT 1) AS thread_key
                FROM event e
                WHERE e.last_updated >= ?
            )
            SELECT * FROM ev WHERE 1=1
        """
        params: list[object] = [_cutoff(window)]

        toks = _tokens(query)
        for t in toks:
            # 一个词要在三个层面都试过：
            #   1. 事件卡自己的标题与摘要
            #   2. 线索名（主体）
            #   3. 成员的抽取结果（主题 / 一句话事实 / 实体）
            # 第 3 条是关键——事件标题常用英文术语（Robotics），
            # 而中文提问是"机器人"，只搜标题会漏。
            like = f"%{t}%"
            sql += (
                " AND (title LIKE ? OR summary LIKE ? OR thread_key LIKE ?"
                " OR EXISTS (SELECT 1 FROM event_item ei2"
                "   JOIN extracted x2 ON x2.raw_id = ei2.raw_id"
                "   WHERE ei2.event_id = ev.id"
                "     AND (x2.topic LIKE ? OR x2.key_claim LIKE ? OR x2.entities LIKE ?)))"
            )
            params.extend([like, like, like, like, like, like])

        sql += " ORDER BY importance DESC, last_updated DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()

        out = []
        for r in rows:
            try:
                dis = len(json.loads(r["disagreements"] or "[]"))
            except json.JSONDecodeError:
                dis = 0
            out.append(
                {
                    "id": r["id"],
                    "title": r["title"],
                    "summary": (r["summary"] or "")[:140],
                    "importance": r["importance"],
                    "source_count": r["source_count"],
                    "last_updated": r["last_updated"],
                    "thread_key": r["thread_key"],
                    "disagreement_count": dis,
                }
            )
        # 统一包一层：既让"返回几条"一目了然，也避免列表被协议层拆成多个内容块
        return {"count": len(out), "events": out}
    finally:
        conn.close()


@server.tool(
    description=(
        "取一张完整事件卡：一句话事实、为什么重要、时间线、多源对照（含原文链接）、"
        "以及来源之间的分歧（带原句引用）。返回约 800 token，只在确实要读细节时调用，"
        "不要为了列标题而调它。id 不存在时返回空对象。"
    ),
    structured_output=False,
)
def get_event(event_id: int) -> dict:
    conn = _connect()
    if conn is None:
        return {"error": _DB_ERROR}
    try:
        data = cards.card_to_dict(conn, int(event_id))
        return data or {}
    finally:
        conn.close()


@server.tool(
    description=(
        "取某个主体（线索）最近的事件序列，用于回答'某家公司最近在做什么'这类追踪问题。"
        "thread_key 用 search_events 返回值里的字段，例如 openai、anthropic。"
        "返回 {thread_key, count, events}；查不到时 count 为 0。"
    ),
    structured_output=False,
)
def get_thread(thread_key: str, days: int = 30) -> dict:
    conn = _connect()
    if conn is None:
        return {"error": _DB_ERROR, "events": []}
    try:
        days = max(1, min(int(days or 30), 180))
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        # 中英文别名一起查，否则"查 google 漏掉谷歌"这类问题会一直存在
        keys = threads.alias_group(thread_key) or [(thread_key or "").strip().lower()]
        placeholders = ",".join("?" * len(keys))
        rows = conn.execute(
            f"""SELECT e.id, e.title, e.summary, e.importance, e.source_count, e.last_updated
                FROM event e
                JOIN event_item ei ON ei.event_id = e.id
                JOIN extracted x ON x.raw_id = ei.raw_id
                WHERE x.thread_key IN ({placeholders}) AND e.last_updated >= ?
                GROUP BY e.id
                ORDER BY e.last_updated DESC""",
            (*keys, cutoff),
        ).fetchall()
        events = [
            {
                "id": r["id"],
                "title": r["title"],
                "summary": (r["summary"] or "")[:140],
                "importance": r["importance"],
                "source_count": r["source_count"],
                "last_updated": r["last_updated"],
            }
            for r in rows
        ]
        return {"thread_key": (thread_key or "").strip().lower(),
                "count": len(events), "events": events}
    finally:
        conn.close()


def main() -> None:
    server.run(transport="stdio")
