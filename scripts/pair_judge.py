"""配对判定（三档）：同一事件 / 同一线索 / 无关。

为什么是三档而不是二分类：
产品分两层——Event（一次性事件，进事件卡）与 Thread（持续线索，进时间线）。
二分类会把"Gemini 2.0 与 2.5 相隔 25 天"硬塞进同一张事件卡，让"6 家报道"这句话失真。
加中间档之后，"另一次发布"进线索，不进事件卡。

    python scripts/pair_judge.py            # 判定全部候选配对
    python scripts/pair_judge.py --th 0.75  # 换召回阈值
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import numpy as np  # noqa: E402

from app import db, embed, llm, prompts  # noqa: E402


def _shared(ea, eb) -> list[str]:
    def load(x):
        try:
            return {str(i).strip().lower() for i in json.loads(x or "[]") if str(i).strip()}
        except json.JSONDecodeError:
            return set()

    return sorted(load(ea) & load(eb))


def _gap(a: str | None, b: str | None) -> float | None:
    def ts(s):
        try:
            return datetime.fromisoformat((s or "").replace("Z", "+00:00"))
        except ValueError:
            return None

    da, dbb = ts(a), ts(b)
    if not da or not dbb:
        return None
    return abs((da - dbb).total_seconds()) / 3600


def _side(row) -> str:
    ents = json.loads(row["entities"] or "[]")
    return (
        f"标题：{row['title']}\n主题：{row['topic']}\n一句话事实：{row['key_claim']}\n"
        f"实体：{'、'.join(ents) if ents else '无'}\n来源：{row['source']}\n"
        f"发布时间：{row['published_at']}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--th", type=float, default=0.70)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    with db.session() as conn:
        rows = conn.execute(
            """SELECT e.raw_id, e.embedding, e.topic, e.entities, e.key_claim,
                      e.thread_key, r.title, r.source, r.published_at
               FROM extracted e JOIN raw_item r ON r.id = e.raw_id
               WHERE e.embedding IS NOT NULL ORDER BY r.published_at DESC"""
        ).fetchall()

        mat = np.vstack([embed.from_blob(r["embedding"]) for r in rows])
        sims = embed.cosine_matrix(mat)
        np.fill_diagonal(sims, -1.0)
        n = len(rows)

        pairs = [(float(sims[i, j]), i, j) for i in range(n) for j in range(i + 1, n)
                 if sims[i, j] >= args.th]
        pairs.sort(reverse=True)
        if args.limit:
            pairs = pairs[: args.limit]
        print(f"候选配对 {len(pairs)} 对（相似度 >= {args.th}）\n")

        out = []
        cost = 0.0
        for k, (sim, i, j) in enumerate(pairs, 1):
            a, b = rows[i], rows[j]
            shared = _shared(a["entities"], b["entities"])
            gap = _gap(a["published_at"], b["published_at"])
            user = (
                f"【报道 A】\n{_side(a)}\n\n【报道 B】\n{_side(b)}\n\n"
                f"结构化信号：共享实体 {len(shared)} 个"
                f"{'（' + '、'.join(shared) + '）' if shared else ''}；"
                f"发布时间差 {f'{gap:.1f} 小时' if gap is not None else '未知'}；"
                f"向量相似度 {sim:.3f}"
            )
            try:
                res = llm.chat_json(
                    stage="judge_pair", system=prompts.JUDGE_RELATION_SYSTEM,
                    user=user, max_tokens=160,
                    note=f"pair {a['raw_id']}-{b['raw_id']}", conn=conn,
                )
                rel = prompts.RelationResult(**res.data)
                cost += res.cost
            except Exception as e:
                print(f"  [{k}/{len(pairs)}] 失败 {type(e).__name__}")
                continue

            out.append({
                "sim": round(sim, 3), "a_id": a["raw_id"], "b_id": b["raw_id"],
                "a_title": a["title"], "b_title": b["title"],
                "a_source": a["source"], "b_source": b["source"],
                "cross_source": a["source"] != b["source"],
                "shared_entities": shared,
                "gap_hours": round(gap, 1) if gap is not None else None,
                "thread_key_a": a["thread_key"], "thread_key_b": b["thread_key"],
                "relation": rel.relation, "reason": rel.reason[:60],
                "confidence": round(rel.confidence, 2),
            })
            print(f"  [{k}/{len(pairs)}] {sim:.3f} {rel.relation:<12} "
                  f"{a['title'][:24]} | {b['title'][:24]}")

        conn.commit()

    (BASE / "data" / "pair_judge.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    stat = {"same_event": 0, "same_thread": 0, "unrelated": 0}
    for r in out:
        stat[r["relation"]] += 1
    print("\n" + "=" * 66)
    print(f"判定分布：同事件 {stat['same_event']} / 同线索 {stat['same_thread']} "
          f"/ 无关 {stat['unrelated']}")
    print(f"本次花费 ¥{cost:.4f}")

    lines = [
        "# D6 配对判定（三档，待人工核对）",
        "",
        f"> 候选 {len(out)} 对（相似度 >= {args.th}）。",
        "> 三档：同事件（同一批次，可合并进一张卡）／同线索（同主体另一次动作，进时间线）／无关。",
        "> 填写方法：在「你的判定」列写 事件 / 线索 / 无关。只需核对前 15 行。",
        "",
        "| # | 相似度 | 共享实体 | 时间差 | 配对 | A | B | 模型 | 你的判定 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for k, r in enumerate(out[:15], 1):
        gap = "-" if r["gap_hours"] is None else f"{r['gap_hours']:.0f}h"
        lines.append(
            f"| {k} | {r['sim']:.3f} | {len(r['shared_entities'])} | {gap} | "
            f"{'跨源' if r['cross_source'] else '同源'} | {r['a_title'][:26]} | "
            f"{r['b_title'][:26]} | {r['relation']} |  |"
        )
    (BASE / "docs" / "D6-pair-judge.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    print("核对表已写入 docs/D6-pair-judge.md")


if __name__ == "__main__":
    main()
