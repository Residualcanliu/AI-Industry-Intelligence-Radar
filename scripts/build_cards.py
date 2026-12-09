"""生成事件卡。

    python scripts/build_cards.py              # 所有事件
    python scripts/build_cards.py --event 2    # 只做某个
    python scripts/build_cards.py --dump       # 顺带打印卡片内容

产物直接写回 event 表，同时可以导出 sample_events.json 给前端开发用。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import cards, db  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", type=int, default=None)
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--export", default=None, help="导出给前端的 JSON 路径")
    ap.add_argument("--missing", action="store_true",
                    help="只处理还没生成卡片、或标记为 dirty 的事件")
    args = ap.parse_args()

    db.init_db()
    total_cost = 0.0

    with db.session() as conn:
        if args.event:
            ids = [args.event]
        elif args.missing:
            # 新建事件时 summary 已经有值（来自种子），所以不能用 summary IS NULL 判断
            # 有没有"做过卡"。timeline 只在卡片生成时写入，它为空才是真的没做过。
            ids = [
                r["id"] for r in conn.execute(
                    "SELECT id FROM event WHERE timeline IS NULL OR dirty=1 ORDER BY id"
                )
            ]
            if not ids:
                print("没有待生成的事件卡")
                return
        else:
            ids = [r["id"] for r in conn.execute("SELECT id FROM event ORDER BY id")]
        print(f"生成 {len(ids)} 张事件卡\n")

        for eid in ids:
            try:
                card, cost = cards.build_card(conn, eid)
            except Exception as e:
                print(f"  #{eid} 失败 {type(e).__name__}: {str(e)[:80]}")
                continue
            if card is None:
                print(f"  #{eid} 无内容，跳过")
                continue
            conn.commit()
            total_cost += cost
            d = cards.card_to_dict(conn, eid)
            print(f"  #{eid} 「{card.title}」 重要度{card.importance} "
                  f"来源{d['source_count']}家 时间线{len(d['timeline'])}条 "
                  f"分歧{len(d['disagreements'])}处  ¥{cost:.4f}")

        print(f"\n本轮花费 ¥{total_cost:.4f}")

        if args.dump:
            for eid in ids:
                d = cards.card_to_dict(conn, eid)
                if not d:
                    continue
                print("\n" + "=" * 70)
                print(f"#{d['id']} {d['title']}")
                print(f"重要性 {d['importance']} · {d['source_count']} 家来源 · "
                      f"{d['first_seen']} ~ {d['last_updated']}")
                print(f"\n【概括】{d['summary']}")
                print(f"\n【重要性】{d['why_it_matters']}")
                print("\n【时间线】")
                for n in d["timeline"]:
                    print(f"  {n['ts']}  {n['text']}  ({n['source']})")
                print(f"\n【多源对照 · {len(d['sources'])} 篇】")
                for s in d["sources"]:
                    print(f"  [{s['site']}] {s['title'][:52]}")
                print("\n【分歧】")
                if not d["disagreements"]:
                    print("  无")
                for g in d["disagreements"]:
                    print(f"  · {g['claim']}")
                    for side in g["sides"]:
                        print(f"      [{side['source']}] “{side['quote'][:80]}”")
                    if g.get("note"):
                        print(f"      说明：{g['note']}")

        if args.export:
            # 导出必须覆盖**全部事件**，不能只导本次生成的。
            # 否则 --missing 跑一次，前端拿到的就只有那几张卡。
            # heat 是读取时算的，库里没有这一列，所以按它的两个主要成分排
            # 用 queries.get_event 而不是 card_to_dict：
            # 导出的样例必须和 /api/events/{id} 完全同形（含 event_type），
            # 否则前端照着样例写完，接上接口才发现字段对不上。
            from app import queries

            all_ids = [
                r["id"] for r in conn.execute(
                    "SELECT id FROM event ORDER BY importance DESC, source_count DESC, id")
            ]
            payload = [queries.get_event(conn, eid) for eid in all_ids]
            payload = [p for p in payload if p]
            path = Path(args.export)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"\n已导出 {len(payload)} 张卡到 {path}")


if __name__ == "__main__":
    main()
