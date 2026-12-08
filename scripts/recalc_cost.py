"""按最新价格表重算历史账本。

为什么需要：`llm_call` 表存的是调用当时的单价算出来的金额。
一旦发现价格表写错（本项目就发生过：flash 输出价记成了 2 元，实际 4 元），
历史金额就全错了。好在表里存了足够的原始数据——ts、tokens_in、tokens_out、
cache_hit——所以可以精确重算，而不是估算。

    python scripts/recalc_cost.py            # 预演，只打印差异
    python scripts/recalc_cost.py --apply    # 写入
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db, ledger  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        rows = conn.execute(
            "SELECT id, ts, stage, model, tokens_in, tokens_out, cache_hit, cost_cny "
            "FROM llm_call ORDER BY id"
        ).fetchall()

        old_total = sum(r["cost_cny"] or 0 for r in rows)
        new_total = 0.0
        changed = 0
        by_stage: dict[str, list[float]] = {}

        for r in rows:
            try:
                at = datetime.fromisoformat(r["ts"].replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                new_total += r["cost_cny"] or 0
                continue

            # 固定费用的调用（search / fetch 按次计费）不重算
            if r["model"] in ("deepseek-search", "deepseek-fetch"):
                cost = r["cost_cny"] or 0
            else:
                hit = r["cache_hit"] or 0
                cost = ledger.estimate_cost(
                    r["model"],
                    miss_tokens=max(0, (r["tokens_in"] or 0) - hit),
                    hit_tokens=hit,
                    out_tokens=r["tokens_out"] or 0,
                    at=at,
                )

            new_total += cost
            if abs(cost - (r["cost_cny"] or 0)) > 1e-6:
                changed += 1
                if args.apply:
                    conn.execute("UPDATE llm_call SET cost_cny=? WHERE id=?", (cost, r["id"]))

            s = by_stage.setdefault(r["stage"], [0.0, 0.0])
            s[0] += r["cost_cny"] or 0
            s[1] += cost

        if args.apply:
            conn.commit()

        print(f"调用 {len(rows)} 条，需修正 {changed} 条")
        print(f"原总额 ¥{old_total:.4f} → 新总额 ¥{new_total:.4f} "
              f"（{'上调' if new_total > old_total else '下调'} "
              f"{(new_total / old_total - 1) * 100 if old_total else 0:.1f}%）\n")
        print(f"{'阶段':<12}{'原':>10}{'新':>10}{'差额':>10}")
        for stage, (o, n) in sorted(by_stage.items(), key=lambda x: -x[1][1]):
            print(f"{stage:<12}{o:>10.4f}{n:>10.4f}{n - o:>+10.4f}")

    if not args.apply:
        print("\n（预演模式，未写入。加 --apply 应用）")


if __name__ == "__main__":
    main()
