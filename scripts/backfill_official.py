"""给已有事件补官方源（存量修复）。

    python scripts/backfill_official.py --dry    # 只看哪些事件缺官方源
    python scripts/backfill_official.py          # 补齐并重建卡片

为什么需要：官方源专项是后加的，在此之前建立的事件卡全都只有二手媒体。
而"某数字只有一家媒体写了、官方没写"这类判断，没有官方原文就立不住。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import cards, db, official  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        events = conn.execute("SELECT id, title FROM event ORDER BY id").fetchall()
        missing = [e for e in events if not official.has_official(conn, e["id"])]
        print(f"共 {len(events)} 个事件，缺官方源 {len(missing)} 个\n")
        for e in missing:
            subject = official.event_subject(conn, e["id"])
            doms = official.domains_for(subject)
            print(f"  #{e['id']} {e['title'][:30]:<32} 主体={subject or '?':<14} 可查 {doms or '无'}")

        if args.dry or not missing:
            return

        total = 0
        for e in missing:
            n = official.backfill_official(conn, e["id"])
            total += n
            print(f"  #{e['id']} 补入 {n} 条")
        conn.commit()

        print(f"\n合计补入 {total} 条，开始重建受影响的卡片")
        cost = 0.0
        for e in missing:
            if conn.execute("SELECT dirty FROM event WHERE id=?", (e["id"],)).fetchone()["dirty"]:
                try:
                    _c, c = cards.build_card(conn, e["id"])
                    conn.execute("UPDATE event SET dirty=0 WHERE id=?", (e["id"],))
                    conn.commit()
                    cost += c
                    print(f"  #{e['id']} 卡片已重建 ¥{c:.4f}")
                except Exception as ex:
                    print(f"  #{e['id']} 重建失败 {type(ex).__name__}")
        print(f"重建花费 ¥{cost:.4f}")


if __name__ == "__main__":
    main()
