"""事件级归并 CLI。

    python scripts/merge_events.py --dry-run --limit 10    # 只看判定，不写库
    python scripts/merge_events.py --recall-only           # 只做召回，不花一分钱
    python scripts/merge_events.py --apply                 # 真的并入

dry-run 打印的表格就是验收依据：判定错的样本会直接暴露，而不是悄悄进库。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db, merge  # noqa: E402


def _holdout(conn) -> None:
    """留一验证：已知正确答案的回归测试。

    做法：对每个事件，临时把一个成员从事件里摘出来，再拿它当"新种子"跑一遍归并判定。
    正确答案一定是"并入"。这样能验证召回、判定、动作三段是否都通，
    而且不依赖人工标注——因为同事件这件事是补源时已经确认过的。
    """
    ctx = merge.load_context(conn)
    events = conn.execute(
        "SELECT id, title FROM event ORDER BY id"
    ).fetchall()

    print(f"{'摘出的成员':<40}{'应并回':<24}{'相似度':>7}{'判定':>14}{'结果':>6}")
    print("-" * 94)

    cost = 0.0
    ok = 0
    total = 0
    for ev in events:
        member = conn.execute(
            """SELECT ei.raw_id, r.title FROM event_item ei
               JOIN raw_item r ON r.id = ei.raw_id
               WHERE ei.event_id = ? AND r.source = 'backfill'
               LIMIT 1""",
            (ev["id"],),
        ).fetchone()
        if member is None:
            print(f"{'（该事件无补源成员，跳过）':<40}{ev['title'][:22]}")
            continue

        # 临时摘出：让这位成员在归并眼里变成"还没进事件"的种子
        conn.execute("DELETE FROM event_item WHERE event_id=? AND raw_id=?",
                     (ev["id"], member["raw_id"]))
        conn.execute("UPDATE raw_item SET status='extracted' WHERE id=?", (member["raw_id"],))
        conn.commit()

        ctx = merge.load_context(conn)
        seed = conn.execute(
            """SELECT e.raw_id, e.topic, e.entities, e.key_claim, e.thread_key,
                      r.title, r.source, r.published_at
               FROM extracted e JOIN raw_item r ON r.id = e.raw_id
               WHERE e.raw_id = ?""",
            (member["raw_id"],),
        ).fetchone()

        d = merge.evaluate(conn, ctx, seed)
        cost += d.cost
        total += 1
        good = d.action == "merged" and d.event_id == ev["id"]
        ok += good
        print(f"{member['title'][:38]:<40}{ev['title'][:22]:<24}{d.sim:>7.3f}"
              f"{(d.relation or d.reason)[:13]:>14}{'通过' if good else '失败':>6}")

        # 还原现场（无论通过与否），避免把库搞脏
        conn.execute("INSERT OR IGNORE INTO event_item (event_id, raw_id) VALUES (?,?)",
                     (ev["id"], member["raw_id"]))
        conn.execute("UPDATE raw_item SET status='clustered' WHERE id=?", (member["raw_id"],))
        conn.commit()

    print("-" * 94)
    print(f"通过 {ok} / {total}，判定花费 ¥{cost:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--dry-run", action="store_true", default=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--recall-only", action="store_true", help="只做向量召回，不调模型")
    ap.add_argument("--rebuild-dirty", action="store_true", help="重建待更新的卡片")
    ap.add_argument("--holdout", action="store_true",
                    help="留一验证：从每个事件拿掉一个成员，看它能否被并回去")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        if args.holdout:
            _holdout(conn)
            return

        if args.rebuild_dirty:
            out = merge.rebuild_dirty(conn)
            print(f"重建 {len(out)} 张卡，花费 ¥{sum(c for _, c in out):.4f}")
            return

        ctx = merge.load_context(conn)
        seeds = conn.execute(
            """SELECT e.raw_id, e.topic, e.entities, e.key_claim, e.thread_key,
                      r.title, r.source, r.published_at
               FROM extracted e JOIN raw_item r ON r.id = e.raw_id
               WHERE r.status = 'extracted'
                 AND e.relevance >= 0.5 AND e.importance >= 3
                 AND e.raw_id NOT IN (SELECT raw_id FROM event_item)
               ORDER BY (e.importance * 2 + e.relevance) DESC, r.published_at DESC
               LIMIT ?""",
            (args.limit,),
        ).fetchall()

        print(f"候选种子 {len(seeds)} 条，已有事件 {len(ctx.event_members)} 个，"
              f"库内向量 {len(ctx.ids)} 条\n")

        header = f"{'新种子':<34}{'候选事件':<26}{'相似度':>7}{'判定':>12}{'动作':>8}"
        print(header)
        print("-" * 90)

        total_cost = 0.0
        merged = 0
        for s in seeds:
            d = merge.evaluate(conn, ctx, s, judge=not args.recall_only)
            total_cost += d.cost
            title = (s["topic"] or s["title"])[:32]
            if d.event_id is not None:
                ev = conn.execute(
                    "SELECT title FROM event WHERE id=?", (d.event_id,)
                ).fetchone()
                ev_title = (ev["title"] if ev else f"#{d.event_id}")[:24]
            else:
                ev_title = "—"
            rel = d.relation or d.reason
            print(f"{title:<34}{ev_title:<26}{d.sim:>7.3f}{rel[:11]:>12}"
                  f"{'并入' if d.action == 'merged' else '新建':>8}")

            if args.apply and d.action == "merged":
                merge.apply_merge(conn, s, d)
                merged += 1

        if args.apply:
            conn.commit()
            print(f"\n已并入 {merged} 条；重建待更新的卡片……")
            out = merge.rebuild_dirty(conn)
            print(f"重建 {len(out)} 张卡，花费 ¥{sum(c for _, c in out):.4f}")

        print(f"\n本轮判定花费 ¥{total_cost:.4f}")
        if not args.apply:
            print("（dry-run，未写库。加 --apply 执行并入）")


if __name__ == "__main__":
    main()
