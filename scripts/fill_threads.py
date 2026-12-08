"""为已有条目补线索键（thread_key）。

线索是"同一主体的连续事件"，实现方式只用主体名做键，不做真正的实体消解。
这一版先把存量 384 条填上，让前端能按主体串时间线；
实体归一化做得好不好，看后续跑出来的线索条数是否合理。

    python scripts/fill_threads.py
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db, threads  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--redo", action="store_true", help="重算全部（改归一化规则时用）")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        where = "" if args.redo else "WHERE thread_key IS NULL"
        rows = conn.execute(f"SELECT raw_id, entities, topic FROM extracted {where}").fetchall()
        print(f"待补线索键 {len(rows)} 条")

        keys: Counter[str] = Counter()
        missing = 0
        for r in rows:
            key = threads.thread_key_of(json.loads(r["entities"] or "[]"), r["topic"])
            if key is None:
                conn.execute(
                    "UPDATE extracted SET thread_key=NULL WHERE raw_id=?", (r["raw_id"],)
                )
                missing += 1
                continue
            conn.execute(
                "UPDATE extracted SET thread_key=? WHERE raw_id=?", (key, r["raw_id"])
            )
            keys[key] += 1
        conn.commit()

        total = conn.execute("SELECT COUNT(*) c FROM extracted").fetchone()["c"]
        filled = conn.execute(
            "SELECT COUNT(*) c FROM extracted WHERE thread_key IS NOT NULL"
        ).fetchone()["c"]
        top = conn.execute(
            "SELECT thread_key, COUNT(*) n FROM extracted WHERE thread_key IS NOT NULL "
            "GROUP BY thread_key ORDER BY n DESC LIMIT 10"
        ).fetchall()
        n_threads = conn.execute(
            "SELECT COUNT(DISTINCT thread_key) c FROM extracted WHERE thread_key IS NOT NULL"
        ).fetchone()["c"]

    print(f"已填 {filled} / {total} 条，无实体无法归类 {missing} 条")
    print(f"线索数 {n_threads}，本次归入多事件线索 {sum(1 for v in keys.values() if v > 1)} 条")
    print("\n事件最多的线索（前 10）：")
    for r in top:
        print(f"  {r['thread_key']:<28} {r['n']} 条")


if __name__ == "__main__":
    main()
