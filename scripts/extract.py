"""L2 结构化抽取。

    python scripts/extract.py --limit 5      # 冒烟
    python scripts/extract.py                # 处理所有 status='new' 的条目
    python scripts/extract.py --source hn --redo

设计要点：
  - 单条失败不中断整批（模型偶发吐非法 JSON，不该让 259 条白跑）
  - 每条都过 ledger 记账，跑完直接能看到花了多少钱
  - 结果写进 extracted 表并把 raw_item.status 推进到 extracted，天然幂等
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import config, db, ledger, llm  # noqa: E402
from app.prompts import SYSTEM_EXTRACT, ExtractResult, build_user_prompt  # noqa: E402


def _load_items(conn, limit, source=None, redo=False):
    where = ["1=1"]
    params: list = []
    if not redo:
        where.append("r.status = 'new'")
    if source:
        where.append("r.source = ?")
        params.append(source)
    sql = (
        "SELECT r.id, r.source, r.title, r.content, r.content_quality "
        "FROM raw_item r WHERE " + " AND ".join(where) +
        " ORDER BY r.published_at DESC"
    )
    if limit:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, params).fetchall()


def _save(conn, raw_id: int, res: ExtractResult, model: str, tin: int, tout: int) -> None:
    conn.execute(
        """
        INSERT INTO extracted
          (raw_id, topic, entities, key_claim, event_type, importance, relevance,
           model, tokens_in, tokens_out, extracted_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(raw_id) DO UPDATE SET
          topic=excluded.topic, entities=excluded.entities, key_claim=excluded.key_claim,
          event_type=excluded.event_type, importance=excluded.importance,
          relevance=excluded.relevance, model=excluded.model,
          tokens_in=excluded.tokens_in, tokens_out=excluded.tokens_out,
          extracted_at=excluded.extracted_at
        """,
        (
            raw_id, res.topic, json.dumps(res.entities, ensure_ascii=False),
            res.key_claim, res.event_type, res.importance, res.relevance,
            model, tin, tout, datetime.now(timezone.utc).isoformat(timespec="seconds"),
        ),
    )
    conn.execute("UPDATE raw_item SET status='extracted' WHERE id=?", (raw_id,))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--source", default=None)
    ap.add_argument("--redo", action="store_true", help="重跑已抽取的条目（改 prompt 时用）")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        rows = _load_items(conn, args.limit, args.source, args.redo)
        print(f"待抽取 {len(rows)} 条，模型 {config.DEEPSEEK_MODEL}")

        ok = fail = 0
        total_cost = 0.0
        low_rel = 0

        for i, r in enumerate(rows, 1):
            prompt = build_user_prompt(r["title"], r["content"], r["source"])
            try:
                result = llm.chat_json(
                    stage="extract", system=SYSTEM_EXTRACT, user=prompt,
                    ref_id=r["id"],
                    note=f"{r['source']} | {r['content_quality']}",
                    conn=conn,
                )
                parsed = ExtractResult(**result.data)
            except Exception as e:  # 单条失败不拖垮整批
                fail += 1
                print(f"  [{i}/{len(rows)}] 失败 id={r['id']} {type(e).__name__}: {str(e)[:80]}")
                continue

            _save(conn, r["id"], parsed, config.DEEPSEEK_MODEL,
                  result.tokens_in, result.tokens_out)
            if i % 10 == 0 or i == len(rows):
                conn.commit()
            ok += 1
            total_cost += result.cost
            if parsed.relevance < 0.3:
                low_rel += 1
            print(f"  [{i}/{len(rows)}] {parsed.event_type:<5} imp={parsed.importance} "
                  f"rel={parsed.relevance:.2f} ¥{result.cost:.5f} {parsed.topic}")

        conn.commit()

    print(f"\n成功 {ok} / 失败 {fail} / 相关度<0.3 {low_rel}")
    print(f"本轮花费 ¥{total_cost:.4f}，平均每条 ¥{total_cost/max(ok,1):.5f}")
    for stage, s in ledger.summarize().items():
        print(f"  账本[{stage}] 调用 {s['calls']} 次，累计 ¥{s['cost']:.4f}，"
              f"输入 {s['tokens_in']} / 输出 {s['tokens_out']} tokens")


if __name__ == "__main__":
    main()
