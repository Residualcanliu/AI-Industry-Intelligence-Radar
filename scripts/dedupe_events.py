"""事件级去重：把已经建重复的事件卡合并掉。

为什么需要：归并原来只在批处理里跑一次，而补源是逐个建事件的，
同一批种子里有多条讲同一件事时（MiniMax M4 出现 4 次、AWS Ergo 4 次），
后面的种子看不见前面刚建的事件，于是各建一张卡。

现在 backfill_one 里已经加了归并前置检查，但**历史遗留的重复要单独清理**。

做法：
    事件两两算"成员间最大相似度" → 高于阈值才送判定 → same_event 才合并
    合并时保留来源更多的那张，把另一张的条目挂过来，再删空壳

    python scripts/dedupe_events.py --dry     # 只看会合并哪些
    python scripts/dedupe_events.py           # 执行
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import cards, db, llm, merge, prompts  # noqa: E402

PAIR_THRESHOLD = 0.82   # 事件级比对比条目级更严：误合并两张卡比漏合并难修复


def event_pairs(ctx, conn) -> list[tuple[float, int, int]]:
    ids = list(ctx.event_members)
    out = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            va, vb = ctx.event_members[a], ctx.event_members[b]
            if not va or not vb:
                continue
            sim = float((ctx.unit[va] @ ctx.unit[vb].T).max())
            if sim >= PAIR_THRESHOLD:
                out.append((sim, a, b))
    out.sort(reverse=True)
    return out


def merge_events(conn, target: int, source: int) -> None:
    """把 source 的成员挂到 target 上，然后删掉 source。"""
    rows = conn.execute("SELECT raw_id FROM event_item WHERE event_id=?", (source,)).fetchall()
    for r in rows:
        conn.execute("INSERT OR IGNORE INTO event_item (event_id, raw_id) VALUES (?,?)",
                     (target, r["raw_id"]))
    conn.execute("DELETE FROM event_item WHERE event_id=?", (source,))
    conn.execute("DELETE FROM event WHERE id=?", (source,))
    conn.execute("UPDATE event SET dirty=1 WHERE id=?", (target,))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        ctx = merge.load_context(conn)
        pairs = event_pairs(ctx, conn)
        print(f"事件 {len(ctx.event_members)} 个，候选重复对 {len(pairs)} 组"
              f"（阈值 {PAIR_THRESHOLD}）\n")

        if not pairs:
            return

        merged = 0
        cost = 0.0
        removed: set[int] = set()
        for sim, a, b in pairs:
            # 已经被合并掉的跳过
            if a in removed or b in removed:
                continue
            ta = conn.execute("SELECT title, summary, source_count FROM event WHERE id=?", (a,)).fetchone()
            tb = conn.execute("SELECT title, summary, source_count FROM event WHERE id=?", (b,)).fetchone()
            if ta is None or tb is None:
                continue

            try:
                res = llm.chat_json(
                    stage="dedupe",
                    system=prompts.JUDGE_RELATION_SYSTEM,
                    user=(f"【已有事件 A】\n{ta['title']}｜{ta['summary'] or ''}\n\n"
                          f"【已有事件 B】\n{tb['title']}｜{tb['summary'] or ''}"),
                    max_tokens=160, note=f"dedupe {a}-{b}", conn=conn,
                )
                rel = prompts.RelationResult(**res.data)
                cost += res.cost
            except Exception as e:
                print(f"  判定失败 {a}-{b}: {type(e).__name__}")
                continue

            flag = "保留" if rel.relation == "same_event" else "跳过"
            print(f"  {sim:.3f} #{a} {ta['title'][:24]} ↔ #{b} {tb['title'][:24]}"
                  f"  → {rel.relation}（{flag}）")
            if rel.relation != "same_event" or args.dry:
                continue

            # 保留来源多的那张
            target, source = (a, b) if (ta["source_count"] or 0) >= (tb["source_count"] or 0) else (b, a)
            merge_events(conn, target, source)
            removed.add(source)
            merged += 1
            print(f"      已合并：#{source} → #{target}")

        if args.dry:
            print("\n（dry-run，未写库）")
            return

        conn.commit()
        print(f"\n合并 {merged} 组，判定花费 ¥{cost:.4f}")

        # 重建被改动的卡片
        dirty = [r["id"] for r in conn.execute("SELECT id FROM event WHERE dirty=1")]
        total = 0.0
        for eid in dirty:
            try:
                _c, c = cards.build_card(conn, eid)
                conn.execute("UPDATE event SET dirty=0 WHERE id=?", (eid,))
                conn.commit()
                total += c
            except Exception as e:
                print(f"  重建 #{eid} 失败 {type(e).__name__}")
        print(f"重建 {len(dirty)} 张卡，花费 ¥{total:.4f}")


if __name__ == "__main__":
    main()
