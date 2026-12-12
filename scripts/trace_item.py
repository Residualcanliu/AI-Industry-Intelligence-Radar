"""追一条新闻卡在链路哪一步。

采集到不等于成为事件：中间隔着抽取、准入（relevance / importance）、
种子选取、补源成事件四道关。任何一道没过，它都不会出现在列表里，
而日志不会报错——所以需要能定点追踪。

    python scripts/trace_item.py --keyword "Astra"
    python scripts/trace_item.py --keyword "Astra" --days 7

输出会指出它停在哪一步，以及下一步该看什么。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db  # noqa: E402

MIN_RELEVANCE = 0.5
MIN_IMPORTANCE = 3


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keyword", required=True, help="标题关键词，大小写不敏感")
    ap.add_argument("--days", type=int, default=14)
    args = ap.parse_args()

    kw = args.keyword.strip()
    db.init_db()
    with db.session() as conn:
        rows = conn.execute(
            """SELECT id, source, status, title, published_at, fetched_at,
                      content_len, dup_of
               FROM raw_item
               WHERE LOWER(title) LIKE ? AND fetched_at >= datetime('now', ?)
               ORDER BY fetched_at DESC""",
            (f"%{kw.lower()}%", f"-{args.days} days"),
        ).fetchall()

        if not rows:
            print(f"库里没有标题含「{kw}」的条目（近 {args.days} 天）。")
            print("说明卡在第一道关：采集阶段就没拿到。查这几处：")
            print("  1. 该源本轮是否请求失败   grep -A3 '采集 openai' /var/log/radar-daily.log | tail -20")
            print("  2. feed 里到底有没有     python scripts/probe_sources.py")
            print("  3. 窗口是否太窄           FIRST_RUN_WINDOW_DAYS 默认 7")
            return

        print(f"命中 {len(rows)} 条：\n")
        for r in rows:
            print(f"── raw_item #{r['id']}  [{r['source']}]  status={r['status']}")
            print(f"   标题: {r['title'][:70]}")
            print(f"   发布: {r['published_at']}   抓取: {r['fetched_at']}")
            print(f"   正文: {r['content_len']} 字   dup_of={r['dup_of']}")

            ex = conn.execute(
                """SELECT relevance, importance, topic, event_type, thread_key
                   FROM extracted WHERE raw_id = ?""", (r["id"],)
            ).fetchone()
            if ex is None:
                print("   ✗ 未抽取——卡在第二道关（status 仍为 new？抽取失败？）")
                print()
                continue

            rel, imp = ex["relevance"] or 0, ex["importance"] or 0
            print(f"   抽取: relevance={rel:.2f}  importance={imp}  "
                  f"type={ex['event_type']}  thread={ex['thread_key']}")

            if rel < MIN_RELEVANCE or imp < MIN_IMPORTANCE:
                print(f"   ✗ 未过准入线（需 relevance≥{MIN_RELEVANCE} 且 "
                      f"importance≥{MIN_IMPORTANCE}）——卡在第三道关")
                print()
                continue

            ev = conn.execute(
                """SELECT e.id, e.title FROM event_item ei
                   JOIN event e ON e.id = ei.event_id WHERE ei.raw_id = ?""",
                (r["id"],),
            ).fetchone()
            if ev:
                print(f"   ✓ 已进事件 #{ev['id']}「{ev['title'][:40]}」")
                print("     没在前台看到？检查该事件是否有卡片（timeline 为空则未成卡）")
            else:
                print("   ✗ 过了准入线但没进任何事件——卡在第四道关")
                print("     原因：补源按重要度排序只挑前 N 个种子，它排在后面没轮上")
                print("     验证：下面这条能查到它就说明还在候选池里")
                pending = conn.execute(
                    """SELECT COUNT(*) c FROM extracted e
                       WHERE e.raw_id = ? AND e.raw_id NOT IN (SELECT raw_id FROM event_item)""",
                    (r["id"],),
                ).fetchone()["c"]
                print(f"     候选池中: {'是' if pending else '否'}")
            print()

        print("补跑一次可以把候选池里的种子往前推：")
        print("  sudo systemctl start --no-block radar-daily.service")


if __name__ == "__main__":
    main()
