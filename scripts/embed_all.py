"""为已抽取条目补向量。

    python scripts/embed_all.py            # 只补缺失的
    python scripts/embed_all.py --redo     # 全部重算（换模型时用）

用来做向量的文本不是标题，而是「标题 + 一句话事实」：
不同媒体给同一件事起的标题差别很大，但模型写出的 key_claim 会自然收敛，
所以后者才是事件同一性的更好信号。
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import config, db, embed, ledger  # noqa: E402


def _embed_text(row) -> str:
    title = (row["title"] or "").strip()
    claim = (row["key_claim"] or "").strip()
    topic = (row["topic"] or "").strip()
    return f"{title}。{topic}。{claim}"[:600]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        where = "WHERE e.embedding IS NULL" if not args.redo else ""
        sql = (
            "SELECT e.raw_id, r.title, e.topic, e.key_claim FROM extracted e "
            "JOIN raw_item r ON r.id = e.raw_id " + where + " ORDER BY e.raw_id"
        )
        if args.limit:
            sql = sql.replace("ORDER BY", f"LIMIT {int(args.limit)} ORDER BY")
        rows = conn.execute(sql).fetchall()
        if not rows:
            print("没有待处理条目（都已向量化）")
            return

        texts = [_embed_text(r) for r in rows]
        print(f"待向量化 {len(texts)} 条，provider={embed.DEFAULT_PROVIDER}")

        started = time.perf_counter()
        mat = embed.embed_texts(texts)
        elapsed = time.perf_counter() - started
        dim = mat.shape[1]
        print(f"完成：{mat.shape[0]} 条 × {dim} 维，耗时 {elapsed:.1f}s")

        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for row, vec in zip(rows, mat):
            conn.execute(
                "UPDATE extracted SET embedding = ?, extracted_at = ? WHERE raw_id = ?",
                (embed.to_blob(vec), now, row["raw_id"]),
            )
        conn.commit()

        # 向量化不按 token 计费（免费额度），仍然记一笔，让调用次数可审计
        ledger.record(
            stage="embed",
            model=f"@cf/baai/bge-m3",
            tokens_in=0,
            tokens_out=0,
            note=f"{len(texts)} 条 / {dim} 维 / {elapsed:.1f}s",
            conn=conn,
        )
        conn.commit()

    print(f"维度校验：配置 {config.EMBEDDING_DIM}，实际 {dim}"
          + ("（不一致，请更新 config.EMBEDDING_DIM）" if dim != config.EMBEDDING_DIM else ""))


if __name__ == "__main__":
    main()
