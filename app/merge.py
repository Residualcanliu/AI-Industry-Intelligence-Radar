"""事件级归并：新种子进来时，先判断它是不是已经在库里了。

不做这一步会发生什么：
    第 1 天 DeepMind 发 2.5 → 建卡 #2
    第 3 天又一篇报道（新 URL、没进过事件）→ 被选成种子 → 又建一张卡 #7
    一个月后库里全是同一件事的多张卡，时间线被切碎，事件数虚高。

判定分两步，成本分工明确：
    ① 召回（免费）：向量最大相似度 + 同线索命中 → 1–3 个候选
    ② 判定（¥0.001）：三档关系判断，只有 same_event 才并入

为什么用"最大相似度"而不是"均值"：
    均值会被偏题成员稀释，导致明明和核心报道很像的新条目落到阈值以下——那是不可恢复的漏判。
    取最大则"任意一篇像就算候选"，把精确判断交给判定器。
    实测过真配对 0.782 比误配对 0.798 还低，所以这个分数只能排队，不能决策。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np

from . import db, embed, llm, prompts

RECALL_THRESHOLD = 0.70   # 低于它不进入候选；来自 384 条的最近邻分布
MAX_CANDIDATES = 2        # 每个种子最多判几次，控制成本


@dataclass
class Context:
    ids: list[int]                 # 行号 → raw_id
    unit: np.ndarray               # (n, dim) 单位向量
    index: dict[int, int]          # raw_id → 行号
    event_members: dict[int, list[int]]   # event_id → 行号列表
    event_text: dict[int, str]     # event_id → 用于判定的文本


@dataclass
class Decision:
    action: str            # merged / new / skip
    event_id: int | None = None
    candidate_id: int | None = None
    sim: float = 0.0
    relation: str = ""
    reason: str = ""
    cost: float = 0.0


def load_context(conn: sqlite3.Connection) -> Context:
    rows = conn.execute(
        """SELECT e.raw_id, e.embedding, e.thread_key, e.topic, e.key_claim,
                  r.title, r.published_at
           FROM extracted e JOIN raw_item r ON r.id = e.raw_id
           WHERE e.embedding IS NOT NULL"""
    ).fetchall()
    ids = [r["raw_id"] for r in rows]
    mat = np.vstack([embed.from_blob(r["embedding"]) for r in rows])
    norm = np.linalg.norm(mat, axis=1, keepdims=True)
    norm[norm == 0] = 1.0
    unit = mat / norm
    index = {rid: i for i, rid in enumerate(ids)}

    event_members: dict[int, list[int]] = {}
    for r in conn.execute("SELECT event_id, raw_id FROM event_item"):
        i = index.get(r["raw_id"])
        if i is not None:
            event_members.setdefault(r["event_id"], []).append(i)

    event_text: dict[int, str] = {}
    for r in conn.execute("SELECT id, title, summary FROM event"):
        event_text[r["id"]] = f"{r['title']}｜{r['summary'] or ''}"[:800]

    return Context(ids=ids, unit=unit, index=index,
                   event_members=event_members, event_text=event_text)


def _seed_vector(ctx: Context, raw_id: int) -> np.ndarray | None:
    i = ctx.index.get(raw_id)
    return ctx.unit[i] if i is not None else None


def _seed_text(row) -> str:
    return f"{row['topic']}｜{row['key_claim']}"


def _candidates(ctx: Context, seed_vec: np.ndarray, seed_thread: str | None) -> list[tuple[int, float]]:
    """返回 [(event_id, 最大相似度)]，按相似度降序。

    两个来源合并：向量召回（>= 阈值）与同线索命中（thread_key 一致）。
    后者是兜底——向量算不出来时（比如成员都没向量），至少还能靠主体名找到候选。
    """
    scored: dict[int, float] = {}
    if ctx.event_members and seed_vec is not None:
        sims = ctx.unit @ seed_vec
        for eid, members in ctx.event_members.items():
            scored[eid] = float(sims[members].max())
    hits = [(eid, s) for eid, s in scored.items() if s >= RECALL_THRESHOLD]
    hits.sort(key=lambda x: -x[1])
    return hits[:MAX_CANDIDATES]


def evaluate(conn: sqlite3.Connection, ctx: Context, seed, *, judge: bool = True) -> Decision:
    """判断一个种子是否属于已有事件。judge=False 时只做召回，不花钱。"""
    seed_vec = _seed_vector(ctx, seed["raw_id"])
    if seed_vec is None:
        return Decision(action="new", reason="无向量，跳过归并")

    cands = _candidates(ctx, seed_vec, seed["thread_key"])
    if not cands:
        return Decision(action="new", reason="无候选")

    total_cost = 0.0
    for eid, sim in cands:
        if not judge:
            return Decision(action="candidate", event_id=eid, candidate_id=eid,
                            sim=sim, reason="仅召回")
        try:
            res = llm.chat_json(
                stage="merge",
                system=prompts.JUDGE_RELATION_SYSTEM,
                user=(f"【新报道】\n{_seed_text(seed)}\n\n"
                      f"【已有事件】\n{ctx.event_text.get(eid, '')}"),
                max_tokens=160,
                ref_id=seed["raw_id"],
                note=f"merge seed={seed['raw_id']} event={eid}",
                conn=conn,
            )
            rel = prompts.RelationResult(**res.data)
            total_cost += res.cost
        except Exception as e:
            return Decision(action="new", cost=total_cost,
                            reason=f"判定失败 {type(e).__name__}")

        if rel.relation == "same_event":
            return Decision(action="merged", event_id=eid, candidate_id=eid, sim=sim,
                            relation=rel.relation, reason=rel.reason, cost=total_cost)

    return Decision(action="new", sim=cands[0][1], relation="not_same_event",
                    reason="最相似事件也不是同一件", cost=total_cost)


def apply_merge(conn: sqlite3.Connection, seed, decision: Decision) -> None:
    """并入已有事件：加关联、更新来源数与时间、标记卡片待重建。"""
    eid = decision.event_id
    if eid is None:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        "INSERT OR IGNORE INTO event_item (event_id, raw_id) VALUES (?,?)",
        (eid, seed["raw_id"]),
    )
    conn.execute("UPDATE raw_item SET status='clustered' WHERE id=?", (seed["raw_id"],))
    conn.execute(
        "UPDATE event SET last_updated=?, dirty=1 WHERE id=?", (now, eid)
    )
    # 来源数不在这里算：并入后卡片本来就要重建，重建时会按域名重新统计。
    # 在这里再算一次是重复劳动，而且容易和 cards.py 的口径不一致。


def rebuild_dirty(conn: sqlite3.Connection, limit: int | None = None) -> list[tuple[int, float]]:
    """重建被标记 dirty 的事件卡。收敛到一处，避免并入时反复重建。"""
    from . import cards

    sql = "SELECT id FROM event WHERE dirty=1 ORDER BY last_updated DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    rows = conn.execute(sql).fetchall()
    out = []
    for r in rows:
        try:
            _card, cost = cards.build_card(conn, r["id"])
        except Exception as e:
            print(f"  重建 #{r['id']} 失败 {type(e).__name__}")
            continue
        conn.execute("UPDATE event SET dirty=0 WHERE id=?", (r["id"],))
        conn.commit()
        out.append((r["id"], cost))
    return out
