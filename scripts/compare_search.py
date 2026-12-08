"""同一组查询词，横向对比三个搜索服务。

评估维度：
    条数、带发布时间比例、独立域名数、跨服务重合度
重合度用 URL 的 Jaccard：太低说明互补（可以叠加用），太高说明重复（没必要都用）。

    python scripts/compare_search.py
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import search  # noqa: E402

QUERIES = [
    ("中文", "开源大模型 发布 参数 权重"),
    ("英文", "open source LLM release weights benchmark"),
    ("事件型", "DeepMind Gemini Robotics 2.5"),
]


def domains(hits) -> set[str]:
    out = set()
    for h in hits:
        host = h.url.split("/")[2] if "://" in h.url else ""
        out.add(host.replace("www.", ""))
    return out


def urls(hits) -> set[str]:
    return {h.url.rstrip("/") for h in hits if h.url}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def main() -> None:
    providers = search.available()
    print(f"可用服务：{', '.join(providers)}\n")
    if not providers:
        print("没有可用搜索服务，请检查 .env")
        return

    results: dict[str, list[set[str]]] = {p: [] for p in providers}

    for label, query in QUERIES:
        print(f"=== {label}：{query} ===")
        print(f"{'服务':<10}{'条数':>5}{'带日期':>7}{'域名数':>7}{'耗时':>7}  前两条")
        print("-" * 88)
        got: dict[str, list] = {}
        for name in providers:
            try:
                import time

                t0 = time.perf_counter()
                hits = search.get_provider(name).search(query, count=8, days=7)
                ms = int((time.perf_counter() - t0) * 1000)
            except Exception as e:
                print(f"{name:<10}  失败：{type(e).__name__}: {str(e)[:40]}")
                got[name] = []
                results[name].append(set())
                continue
            got[name] = hits
            results[name].append(urls(hits))
            dated = sum(1 for h in hits if h.has_date)
            sample = " | ".join(h.title[:18] for h in hits[:2])
            print(f"{name:<10}{len(hits):>5}{dated:>7}{len(domains(hits)):>7}{ms:>6}ms  {sample}")

        # 两两重合度
        if len(got) > 1:
            names = [n for n in providers if got.get(n)]
            for i in range(len(names)):
                for j in range(i + 1, len(names)):
                    a, b = urls(got[names[i]]), urls(got[names[j]])
                    print(f"    重合度 {names[i]} ∩ {names[j]}: "
                          f"{jaccard(a, b):.0%}（交集 {len(a & b)} 条）")
        print()

    print("=== 三个查询的整体重合度 ===")
    names = [n for n in providers if any(results[n])]
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            all_a = set().union(*results[names[i]])
            all_b = set().union(*results[names[j]])
            print(f"  {names[i]} ∩ {names[j]}: {jaccard(all_a, all_b):.0%}")


if __name__ == "__main__":
    main()
