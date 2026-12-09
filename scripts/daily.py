"""每日管线：一条命令跑完采集到成卡。

    python scripts/daily.py                 # 完整跑
    python scripts/daily.py --dry           # 只采集，不花钱
    python scripts/daily.py --seeds 5 --extract-limit 20   # 小规模验证

顺序是有讲究的，不能调换：
    collect → extract → embed → merge → backfill → build_cards
    · merge 必须在 backfill 之前：先把"已经在库里的事件"认出来，
      否则同一件事会被重新建一张卡
    · build_cards 放最后：并入新成员后卡片需要重建，统一在收尾做一次

为什么用 subprocess 而不是 import：
    每个步骤本身就是独立 CLI，保留它们的进度输出，出问题时能一眼看出卡在哪一步。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PY = sys.executable


def run(title: str, script: str, *args: str) -> float:
    print(f"\n{'=' * 62}\n▶ {title}\n{'=' * 62}")
    t0 = time.perf_counter()
    proc = subprocess.run(
        [PY, str(BASE / "scripts" / script), *args],
        cwd=str(BASE),
    )
    dt = time.perf_counter() - t0
    if proc.returncode != 0:
        print(f"✗ {title} 失败（exit {proc.returncode}），后续步骤中止")
        sys.exit(proc.returncode)
    print(f"✓ {title} 完成，耗时 {dt:.1f}s")
    return dt


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只采集，不做任何 LLM 调用")
    ap.add_argument("--extract-limit", type=int, default=None)
    ap.add_argument("--merge-limit", type=int, default=20)
    ap.add_argument("--seeds", type=int, default=15)
    args = ap.parse_args()

    started = time.perf_counter()
    run("1/7 采集", "collect.py")

    if args.dry:
        print("\n[dry] 采集已完成，未调用任何模型。")
        return

    ext_args = ["--limit", str(args.extract_limit)] if args.extract_limit else []
    run("2/7 结构化抽取", "extract.py", *ext_args)
    # 向量化必须显式跑：归并靠向量召回，缺向量的条目会被当作"无候选"直接新建事件，
    # 结果就是同一件事第二天被建成新卡。之前漏了这步，379 条没有向量。
    run("3/7 向量化", "embed_all.py")
    run("4/7 事件归并", "merge_events.py", "--apply", "--limit", str(args.merge_limit))
    run("5/7 补源建事件", "backfill.py", "--seeds", str(args.seeds))
    # 导出到 data/（被 gitignore）。docs/ 下那份是"发布快照"，由维护者确认后再复制过去——
    # 若让跑批直接写 docs/，服务器每天都会改脏一个被 git 跟踪的文件，git pull 必冲突。
    run("6/7 生成事件卡", "build_cards.py", "--missing",
        "--export", "data/sample_events.json")
    # 最后一步体检：链路"没报错"不等于"数据对"，这一轮已经吃过两次静默失效的亏
    run("7/7 链路体检", "health.py")

    total = time.perf_counter() - started
    print(f"\n{'=' * 62}")
    print(f"全流程完成，总耗时 {total / 60:.1f} 分钟")

    # 收尾统一报一次账，避免每步各说各话
    import sqlite3

    conn = sqlite3.connect(BASE / "data" / "radar.db")
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT COUNT(*) n, SUM(cost_cny) c FROM llm_call "
        "WHERE ts >= datetime('now', '-3 hours')"
    ).fetchone()
    total_row = conn.execute("SELECT SUM(cost_cny) c FROM llm_call").fetchone()
    print(f"本次调用 {row['n']} 次，花费 ¥{row['c'] or 0:.4f}")
    print(f"账本累计 ¥{total_row['c'] or 0:.4f}")
    conn.close()


if __name__ == "__main__":
    main()
