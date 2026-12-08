"""窗口内聚类：先看分布，再定阈值。

这里刻意不写"自动调参"，原因很简单——没有一个可信的人工标注之前，
任何自动调参都只是让数字好看。所以这个脚本只做三件事：
  1. 打印最近邻相似度分布（0.70–1.00 分桶）
  2. 打印最相似的若干对，供人工判断"是不是同一件事"
  3. 用几个候选阈值跑一遍，看簇的数量与大小怎么变
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db, embed  # noqa: E402


def greedy_cluster(sims: np.ndarray, threshold: float, order: np.ndarray) -> list[list[int]]:
    """贪心聚类：按时间倒序遍历，与已有簇的成员平均相似度过线就并入。

    用"平均相似度"而不是"和簇心比"，是因为簇心会随成员增加而漂移，
    早期并入的噪音会把簇心拉走，后面就越并越歪。
    """
    clusters: list[list[int]] = []
    for i in order:
        best, best_sim = -1, 0.0
        for ci, members in enumerate(clusters):
            s = float(sims[i, members].mean())
            if s > best_sim:
                best, best_sim = ci, s
        if best >= 0 and best_sim >= threshold:
            clusters[best].append(int(i))
        else:
            clusters.append([int(i)])
    return clusters


def main() -> None:
    with db.session() as conn:
        rows = conn.execute(
            """
            SELECT e.raw_id, e.embedding, e.topic, e.key_claim, e.importance,
                   r.title, r.source, r.published_at, r.content_quality
            FROM extracted e JOIN raw_item r ON r.id = e.raw_id
            WHERE e.embedding IS NOT NULL
            ORDER BY r.published_at DESC
            """
        ).fetchall()

    if not rows:
        print("没有向量，先跑 scripts/embed_all.py")
        return

    mat = np.vstack([embed.from_blob(r["embedding"]) for r in rows])
    sims = embed.cosine_matrix(mat)
    n = len(rows)
    np.fill_diagonal(sims, -1.0)
    print(f"条目 {n} 条，维度 {mat.shape[1]}，相似度矩阵 {n}×{n}")

    # ---- 1. 最近邻分布 ----
    top1 = sims.max(axis=1)
    print("\n最近邻相似度分布（每条取最像的那一条）")
    edges = [0.70, 0.75, 0.78, 0.80, 0.82, 0.85, 0.88, 0.90, 0.95, 1.01]
    for lo, hi in zip(edges, edges[1:], strict=False):
        c = int(((top1 >= lo) & (top1 < hi)).sum())
        bar = "█" * int(c / max(n, 1) * 60)
        print(f"  {lo:.2f}-{hi if hi <= 1 else 1.0:.2f}  {c:>4}  {bar}")
    print(f"  中位数 {np.median(top1):.3f}  最高 {top1.max():.3f}")

    # ---- 2. 最相似的若干对 ----
    print("\n最相似的前 15 对（人工判断是否同一件事）")
    pairs = [(sims[i, j], i, j) for i in range(n) for j in range(i + 1, n) if sims[i, j] > 0]
    pairs.sort(reverse=True)
    for sim, i, j in pairs[:15]:
        a, b = rows[i], rows[j]
        print(f"  {sim:.3f}  [{a['source']}] {a['title'][:34]}")
        print(f"           [{b['source']}] {b['title'][:34]}")

    # ---- 3. 不同阈值下的簇结构 ----
    print("\n阈值 → 簇结构")
    order = np.arange(n)  # rows 已按时间倒序
    for th in (0.75, 0.78, 0.80, 0.82, 0.84, 0.86, 0.88):
        clusters = greedy_cluster(sims, th, order)
        multi = [c for c in clusters if len(c) > 1]
        sizes = sorted((len(c) for c in multi), reverse=True)
        print(f"  {th:.2f}  簇 {len(clusters):>3}  多成员簇 {len(multi):>3}  "
              f"最大 {sizes[0] if sizes else 0:>2}  前五 {sizes[:5]}")


if __name__ == "__main__":
    main()
