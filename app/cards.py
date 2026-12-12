"""事件卡生成。

它是整条链路的出口，同时服务三个消费方：网页详情页、MCP 工具、长期沉淀。
所以这里多做两件事，而这两件事决定了它是否可信：

1) **引用校验**：模型给的 quote 必须能在原文里逐字找到，找不到就丢弃并使计数归零。
   不做这一步，分歧点就会变成模型编造的"各家说法"。
2) **链接回填**：quote 里的 url 不用模型给的，用我们自己的原文链接，
   避免出现地址错位（模型很擅长把 A 的说法安到 B 的链接上）。
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime

from . import llm, official, prompts, sites, timeutil


def load_items(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT r.id, r.source, r.title, r.url, r.published_at, r.content, r.meta,
                  e.key_claim, e.thread_key
           FROM event_item ei
           JOIN raw_item r ON r.id = ei.raw_id
           LEFT JOIN extracted e ON e.raw_id = r.id
           WHERE ei.event_id = ?
           ORDER BY r.published_at""",
        (event_id,),
    ).fetchall()
    items = []
    for r in rows:
        meta = {}
        try:
            meta = json.loads(r["meta"] or "{}")
        except json.JSONDecodeError:
            pass
        items.append(
            {
                "raw_id": r["id"],
                "source": r["source"],
                # site 是给人看的名字，host 是给计数用的唯一键
                "site": meta.get("site") or sites.host_of(r["url"]) or r["source"],
                "host": sites.host_of(r["url"]),
                "title": r["title"],
                "url": r["url"],
                "published_at": r["published_at"],
                "content": r["content"] or "",
                "key_claim": r["key_claim"] or "",
                "thread_key": r["thread_key"],
            }
        )
    return items


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _find_source(quote: str, items: list[dict]) -> dict | None:
    """在一组报道里找出这句引文出自哪一篇，并顺带完成校验。

    只要能在任意一篇原文里找到（去空白后逐字包含），就算通过。
    这一步同时解决了"哪句是谁说的"，比信任模型标注的来源可靠。
    """
    q = _norm(quote)
    if len(q) < 8:
        return None
    for it in items:
        if q in _norm(it["content"]) or q in _norm(it["title"]):
            return it
    return None


def build_card(conn: sqlite3.Connection, event_id: int, *, max_tokens: int = 2600):
    items = load_items(conn, event_id)
    if not items:
        return None, 0.0

    res = llm.chat_json(
        stage="card",
        system=prompts.EVENT_CARD_SYSTEM,
        user=prompts.build_card_prompt(items),
        max_tokens=max_tokens,
        ref_id=event_id,
        note=f"event {event_id} / {len(items)} 篇",
        conn=conn,
    )
    card = prompts.EventCard(**res.data)

    # ---- 引用校验 + 链接回填 ----
    # 两种合法形态：① 有原句且能在原文里逐字找到；② 明确声明"未说明"，不引句。
    # 第二种必须支持——分歧的常见形态就是"说了 vs 没说"，"没说"没有句子可引。
    by_name = {}
    for it in items:
        by_name.setdefault(it["site"].lower(), it)
        by_name.setdefault(it["source"].lower(), it)

    kept, dropped = [], 0
    for d in card.disagreements:
        sides, has_quote = [], False
        for s in d.sides:
            if not (s.quote or "").strip():
                it = by_name.get((s.source or "").lower())
                sides.append(
                    prompts.DisagreementSide(
                        source=(it["site"] if it else s.source) or "未说明",
                        quote="",
                        url=(it["url"] if it else ""),
                    )
                )
                continue
            src = _find_source(s.quote, items)
            if src is None:
                dropped += 1
                continue
            has_quote = True
            sides.append(
                prompts.DisagreementSide(
                    source=src["site"], quote=s.quote.strip(), url=src["url"]
                )
            )
        # 少于两方不叫分歧；全是"未说明"也不成其为分歧
        if len(sides) >= 2 and has_quote:
            kept.append(
                prompts.Disagreement(
                    claim=d.claim.strip(), sides=sides, note=d.note.strip()
                )
            )
    card.disagreements = kept

    # ---- 时间线补链接：按来源名对回真实地址 ----
    by_site = {}
    for it in items:
        by_site.setdefault(it["site"].lower(), it)
        by_site.setdefault(it["source"].lower(), it)
    for node in card.timeline:
        if not node.url:
            hit = by_site.get(node.source.lower())
            node.url = hit["url"] if hit else ""

    _save(conn, event_id, card, items)
    return card, res.cost


def _save(conn: sqlite3.Connection, event_id: int, card, items: list[dict]) -> None:
    # 来源数按域名去重：一个站点发了三篇，仍然是一家
    hosts = {it["host"] for it in items if it["host"]}
    source_count = len(hosts) if hosts else len({it["site"] for it in items})
    # 统一成带偏移的 UTC：来源时间有的带时区有的不带，直接入库会让排序在边界上出错
    stamps = [timeutil.to_utc_iso(it["published_at"]) for it in items if it["published_at"]]
    stamps = [s for s in stamps if s]
    first_seen = min(stamps) if stamps else None
    last_seen = max(stamps) if stamps else None
    conn.execute(
        """UPDATE event SET title=?, summary=?, why_it_matters=?, importance=?,
               first_seen=?, last_updated=?, source_count=?, timeline=?, disagreements=?
           WHERE id=?""",
        (
            card.title, card.summary, card.why_it_matters, card.importance,
            first_seen, last_seen, source_count,
            json.dumps([n.model_dump() for n in card.timeline], ensure_ascii=False),
            json.dumps([d.model_dump() for d in card.disagreements], ensure_ascii=False),
            event_id,
        ),
    )


def card_to_dict(conn: sqlite3.Connection, event_id: int) -> dict | None:
    """给 API 与 MCP 共用的返回形状。

    原则：能单独取用的字段都拆成顶层键，不要嵌套三层以上，
    否则 MCP 的调用方要写很深的取值路径。
    """
    row = conn.execute(
        """SELECT id, title, summary, why_it_matters, importance, first_seen,
                  last_updated, source_count, timeline, disagreements
           FROM event WHERE id=?""",
        (event_id,),
    ).fetchone()
    if row is None:
        return None

    items = load_items(conn, event_id)
    thread_key = next((it["thread_key"] for it in items if it["thread_key"]), None)

    def _json(s):
        try:
            return json.loads(s or "[]")
        except json.JSONDecodeError:
            return []

    def _recent_first(nodes: list[dict]) -> list[dict]:
        """时间轴统一按"最近在前"输出。

        为什么在读取时排而不是只靠生成时排：
        已经入库的卡片是按旧规则（正序）生成的，改 prompt 不会改写它们。
        在出口处统一排序，历史卡片也能立刻变成新口径，不用花一分钱重建。
        """
        def key(n: dict) -> str:
            return str(n.get("ts") or "")

        try:
            return sorted(nodes, key=key, reverse=True)
        except (TypeError, ValueError):
            return nodes

    # 排序键。
    # 为什么需要它：importance 由每张卡独立打分，生成时看不到其他卡，
    # 天然没有"相对高低"——11 个事件全落在 4 分是常态，不是打分坏了。
    # 所以再给一个可解释的合成热度，让前端在 importance 相同时仍有区分度。
    disagreements = _json(row["disagreements"])
    official_domains = [d for ds in official.OFFICIAL.values() for d in ds]

    def _is_official(url: str) -> bool:
        host = sites.host_of(url)
        return any(host == d or host.endswith("." + d) for d in official_domains)

    official_count = sum(1 for it in items if _is_official(it["url"]))
    heat = (row["source_count"] or 0) * 2 + min(official_count, 2) * 2 + min(len(disagreements), 3)

    return {
        "id": row["id"],
        "title": row["title"],
        "heat": heat,
        "summary": row["summary"],
        "why_it_matters": row["why_it_matters"],
        "importance": row["importance"],
        "first_seen": row["first_seen"],
        "last_updated": row["last_updated"],
        "source_count": row["source_count"],
        "thread_key": thread_key,
        "timeline": _recent_first(_json(row["timeline"])),
        "disagreements": disagreements,
        "official_source_count": official_count,
        "sources": [
            {
                "site": it["site"],
                "title": it["title"],
                "url": it["url"],
                "published_at": it["published_at"],
                "key_claim": it["key_claim"],
            }
            for it in items
        ],
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
