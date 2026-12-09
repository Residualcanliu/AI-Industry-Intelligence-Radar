"""诊断正文抓取失败的原因分布。

背景：回填时 112 个候选只入库 48 条，我先前笼统说成"抓取失败率 40%"，
但那个数字里混了"太旧""重复"。这里只测真正抓不到正文的那部分。

做法：用搜索拿到一批 url，逐个抓，按失败原因归类：
    http_error  网站拒绝 / 4xx / 5xx
    non_html    PDF、图片等非网页
    empty       200 但抽不出正文（多半是 JS 渲染或反爬空壳）
    thin        抽出来太短（付费墙预览、摘要页）
    timeout     连不上 / 超时

只发 HTTP 请求，不调用模型，零成本。

    python scripts/diagnose_fetch.py --queries 3 --per 10
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import httpx  # noqa: E402

from app import extract, search, sites  # noqa: E402

QUERIES = [
    "开源大模型 发布 权重",
    "AI 智能体 框架 上线",
    "大模型 推理 加速 部署",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; ai-radar/0.1)",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def probe(url: str) -> tuple[str, str, int]:
    """返回 (结论, 补充说明, 正文字数)。"""
    try:
        r = httpx.get(url, timeout=20, follow_redirects=True, headers=HEADERS)
    except httpx.TimeoutException:
        return "timeout", "20s 未响应", 0
    except httpx.HTTPError as e:
        return "timeout", type(e).__name__, 0

    ctype = (r.headers.get("content-type") or "").lower()
    if r.status_code >= 400:
        kind = "http_error"
        if r.status_code in (401, 403):
            kind = "http_error"
        return kind, f"HTTP {r.status_code}", 0
    if not any(t in ctype for t in ("html", "xml", "text/plain")):
        return "non_html", ctype.split(";")[0][:24] or "未知", 0
    if len(r.text) < 500:
        return "empty", f"响应仅 {len(r.text)} 字节", 0

    try:
        text = extract.extract_sync(r.text, url)
    except Exception as e:
        return "empty", f"抽取异常 {type(e).__name__}", 0

    n = len(text.strip())
    if n == 0:
        return "empty", f"页面 {len(r.text) // 1024}KB 但正文 0 字", 0
    if n < 400:
        return "thin", f"正文仅 {n} 字", n
    return "ok", "", n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", type=int, default=3)
    ap.add_argument("--per", type=int, default=10)
    ap.add_argument("--provider", default="tavily")
    args = ap.parse_args()

    provider = search.get_provider(args.provider)
    urls: list[str] = []
    seen: set[str] = set()
    for q in QUERIES[: args.queries]:
        try:
            hits = provider.search(q, count=args.per, days=7)
        except Exception as e:
            print(f"搜索失败 {q[:20]}: {type(e).__name__}")
            continue
        for h in hits:
            if h.url and h.url not in seen:
                seen.add(h.url)
                urls.append(h.url)

    print(f"抓到 {len(urls)} 个待测 url，开始逐个探测\n")
    print(f"{'结论':<11}{'站点':<26}{'字数':>6}  说明 / 标题")
    print("-" * 96)

    rows = []
    for u in urls:
        verdict, detail, n = probe(u)
        host = sites.host_of(u)
        rows.append((verdict, host, n, detail, u))
        print(f"{verdict:<11}{host[:25]:<26}{n:>6}  {detail}  {u[:52]}")

    print("-" * 96)
    c = Counter(r[0] for r in rows)
    total = len(rows)
    for k in ("ok", "thin", "empty", "http_error", "non_html", "timeout"):
        if c[k]:
            print(f"  {k:<11}{c[k]:>3}  {c[k] / total:.0%}")

    print("\n按站点看失败（失败 >= 2 次的）：")
    by_host: dict[str, list[str]] = {}
    for verdict, host, _n, _d, _u in rows:
        by_host.setdefault(host, []).append(verdict)
    for host, vs in sorted(by_host.items(), key=lambda x: -x[1].count("ok")):
        bad = [v for v in vs if v != "ok"]
        if len(bad) >= 2:
            print(f"  {host:<28} 失败 {len(bad)}/{len(vs)}  原因 {Counter(bad).most_common(2)}")


if __name__ == "__main__":
    main()
