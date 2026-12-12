"""算"多源 vs 单源"的提升倍数。

    提升倍数 = M（多源去重后有效条数） / N（单源去重后有效条数）

三个定义必须先说清，否则数字不可比：

    去重   先按 url_norm 去完全相同的链接，再按 simhash 去近似重复
           （同一篇文章被转载到不同域名的情况，url 不同但内容指纹接近）
    有效   已抽取且 relevance >= 0.5。低于这个值的内容与 AI 行业动态关系不大，
           留着只会稀释"有效"的含义
    单源   逐个源单独统计，取平均与最高两个口径。只看平均会被弱源拉低，
           只看最高又太乐观，两个都给

另外分两套口径：
    全量    包含 backfill（补源）与 history（历史回填）这两个人工通道
    仅自动   只算 11 个自动采集源，这才是"采集器本身"的真实产出

    python scripts/measure_lift.py
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db  # noqa: E402

VALID_RELEVANCE = 0.5
MANUAL = {"backfill", "history"}


def load(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT r.source, r.id, r.url_norm, r.simhash, x.relevance
           FROM raw_item r JOIN extracted x ON x.raw_id = r.id
           WHERE r.status = 'extracted'"""
    ).fetchall()
    return [
        {
            "source": r["source"],
            "url_norm": (r["url_norm"] or "").strip(),
            "simhash": r["simhash"],
            "valid": (r["relevance"] or 0) >= VALID_RELEVANCE,
        }
        for r in rows
    ]


def dedup(rows: list[dict]) -> list[dict]:
    """先 URL 后指纹，两级去重。"""""
    seen_url: set[str] = set()
    seen_fp: set[int] = set()
    out = []
    for r in rows:
        if r["url_norm"] and r["url_norm"] in seen_url:
            continue
        if r["simhash"] and r["simhash"] in seen_fp:
            continue
        if r["url_norm"]:
            seen_url.add(r["url_norm"])
        if r["simhash"]:
            seen_fp.add(r["simhash"])
        out.append(r)
    return out


def report(rows: list[dict], label: str) -> dict:
    total_raw = len(rows)
    uniq = dedup(rows)
    valid = [r for r in uniq if r["valid"]]

    per_source = defaultdict(list)
    for r in uniq:
        per_source[r["source"]].append(r)

    print(f"\n{'=' * 62}\n{label}\n{'=' * 62}")
    print(f"{'源':<12}{'原始':>6}{'去重后':>8}{'有效':>6}{'有效率':>8}")
    print("-" * 62)

    counts = []
    for src, items in sorted(per_source.items(), key=lambda x: -len(x[1])):
        v = sum(1 for i in items if i["valid"])
        counts.append(v)
        rate = v / len(items) if items else 0
        print(f"{src:<12}{len(items):>6}{len(items):>8}{v:>6}{rate:>8.0%}")

    m = len(valid)
    n_avg = sum(counts) / len(counts) if counts else 0
    n_max = max(counts) if counts else 0
    counts_sorted = sorted(counts)
    n_med = counts_sorted[len(counts_sorted) // 2] if counts_sorted else 0

    print("-" * 62)
    print(f"{'合计':<12}{total_raw:>6}{len(uniq):>8}{m:>6}"
          f"{m / len(uniq):>8.0%}" if uniq else "")
    print(f"\n  M（多源去重后有效）      = {m}")
    print(f"  N（单源平均）            = {n_avg:.1f}   → 提升 {m / n_avg:.2f} 倍" if n_avg else "")
    print(f"  N（单源中位数）          = {n_med}      → 提升 {m / n_med:.2f} 倍" if n_med else "")
    print(f"  N（最强单源）            = {n_max}      → 提升 {m / n_max:.2f} 倍" if n_max else "")

    return {"m": m, "n_avg": n_avg, "n_med": n_med, "n_max": n_max,
            "sources": len(counts), "raw": total_raw, "uniq": len(uniq)}


def main() -> None:
    db.init_db()
    with db.session() as conn:
        rows = load(conn)

    auto = [r for r in rows if r["source"] not in MANUAL]
    all_rows = report(rows, "口径一：全部通道（含 backfill / history）")
    auto_rows = report(auto, "口径二：仅 11 个自动采集源")

    print(f"\n{'=' * 62}\n汇总\n{'=' * 62}")
    print(f"{'口径':<22}{'M':>6}{'N均':>8}{'N中位':>8}{'N最高':>8}{'提升(均)':>10}")
    print("-" * 62)
    for label, d in (("全量", all_rows), ("仅自动", auto_rows)):
        ratio = d["m"] / d["n_avg"] if d["n_avg"] else 0
        print(f"{label:<22}{d['m']:>6}{d['n_avg']:>8.1f}{d['n_med']:>8}"
              f"{d['n_max']:>8}{ratio:>9.2f}x")


if __name__ == "__main__":
    main()
