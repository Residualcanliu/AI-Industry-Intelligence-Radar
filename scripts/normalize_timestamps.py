"""把库里已有的裸时间补上 UTC 偏移。

背景：部分 feed 与搜索接口返回的时间不带时区，历史上有过原样入库的情况。
写入侧已经修掉（app/timeutil.py），存量还得洗一次，否则排序和窗口判定会在边界上出错。

口径：只处理形如 `2026-12-08T21:05:36` 的值，补成 `...+00:00`。
母数据库按 UTC 解释——feedparser 的 published_parsed 是 UTC 结构，
搜索接口返回的也是 GMT，两者都不该按本地时区读。

    python scripts/normalize_timestamps.py --dry    # 只看数量
    python scripts/normalize_timestamps.py          # 执行
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db  # noqa: E402
from app.timeutil import is_naive_iso, to_utc_iso  # noqa: E402

# (表, 列, 主键) —— 只洗时间列，不碰别的
TARGETS = [
    ("raw_item", "published_at", "id"),
    ("raw_item", "fetched_at", "id"),
    ("event", "first_seen", "id"),
    ("event", "last_updated", "id"),
    ("llm_call", "ts", "id"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    db.init_db()
    total = 0
    with db.session() as conn:
        for table, col, pk in TARGETS:
            try:
                rows = conn.execute(
                    f"SELECT {pk} AS k, {col} AS v FROM {table} WHERE {col} IS NOT NULL"
                ).fetchall()
            except Exception as e:
                print(f"  跳过 {table}.{col}：{type(e).__name__}")
                continue

            naive = [(r["k"], r["v"]) for r in rows if is_naive_iso(r["v"])]
            if not naive:
                print(f"  {table}.{col:<14} 共 {len(rows):>5} 行，裸时间 0")
                continue
            print(f"  {table}.{col:<14} 共 {len(rows):>5} 行，裸时间 {len(naive)}")
            total += len(naive)
            if args.dry:
                continue
            for k, v in naive:
                conn.execute(f"UPDATE {table} SET {col} = ? WHERE {pk} = ?",
                             (to_utc_iso(v), k))
            conn.commit()

    if args.dry:
        print(f"\n共 {total} 个裸时间待补（dry-run，未写库）")
    else:
        print(f"\n已修正 {total} 个")


if __name__ == "__main__":
    main()
