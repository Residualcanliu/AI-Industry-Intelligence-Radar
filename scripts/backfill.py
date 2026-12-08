"""主动补源 CLI。

    python scripts/backfill.py --seeds 3          # 试跑 3 个种子
    python scripts/backfill.py --seeds 10         # 扩到 10 个
    python scripts/backfill.py --seeds 5 --reset  # 清空事件表后重跑
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import backfill, db, ledger  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--reset", action="store_true", help="清空 event 表重跑")
    args = ap.parse_args()

    db.init_db()

    with db.session() as conn:
        if args.reset:
            conn.execute("DELETE FROM event_item")
            conn.execute("DELETE FROM event")
            conn.execute("UPDATE raw_item SET status='extracted' WHERE status='clustered'")
            conn.execute("DELETE FROM raw_item WHERE source='backfill'")
            conn.commit()
            print("已重置事件表与补源条目")

        seeds = backfill.pick_seeds(conn, args.seeds)
        print(f"选出 {len(seeds)} 个种子事件\n")

        stats = backfill.BackfillStats()
        for i, seed in enumerate(seeds, 1):
            print(f"[{i}/{len(seeds)}] {seed['topic'][:40]}  (来源 {seed['source']})")
            backfill.backfill_one(conn, seed, stats)
            print()

        print("-" * 60)
        print(backfill.summarize_stats(stats))

        print("\n生成的事件：")
        for r in conn.execute(
            """SELECT e.id, e.title, e.source_count, e.importance,
                      GROUP_CONCAT(r.source) AS srcs
               FROM event e JOIN event_item ei ON ei.event_id = e.id
               JOIN raw_item r ON r.id = ei.raw_id
               GROUP BY e.id ORDER BY e.source_count DESC, e.importance DESC"""
        ):
            print(f"  #{r['id']} 来源 {r['source_count']} 家 [{r['srcs']}]  "
                  f"重要度 {r['importance']}  {r['title'][:40]}")


if __name__ == "__main__":
    main()
