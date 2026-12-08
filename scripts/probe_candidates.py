"""候选源探测：决定要不要扩源、扩哪几个。

原则同 D1：**先测再接**。原项目声称 8 个源，实测 4 个不可达。
所以任何"我觉得这个源不错"的判断，都要先跑一遍这个脚本。

只发 HTTP 请求，不调用模型，零成本。

    python scripts/probe_candidates.py
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import feedparser  # noqa: E402
import httpx  # noqa: E402

UA = "Mozilla/5.0 (compatible; ai-radar/0.1; +https://github.com/Residualcanliu)"

CANDIDATES: list[tuple[str, str, str]] = [
    # (名称, URL, 类型：feed / api / html)
    ("Anthropic News", "https://www.anthropic.com/news", "html"),
    ("Anthropic RSS?", "https://www.anthropic.com/rss.xml", "feed"),
    ("DeepMind Blog", "https://deepmind.google/blog/", "html"),
    ("DeepMind RSS?", "https://deepmind.google/blog/rss.xml", "feed"),
    ("Google Blog AI", "https://blog.google/technology/ai/rss/", "feed"),
    ("Microsoft Research", "https://www.microsoft.com/en-us/research/feed/", "feed"),
    ("NVIDIA Blog", "https://blogs.nvidia.com/feed/", "feed"),
    ("Meta AI RSS?", "https://ai.meta.com/blog/rss/", "feed"),
    ("Mistral News", "https://mistral.ai/news", "html"),
    ("Lobsters", "https://lobste.rs/rss", "feed"),
    ("Reddit LocalLLaMA", "https://www.reddit.com/r/LocalLLaMA/.rss", "feed"),
    ("机器之心 RSS?", "https://www.jiqizhixin.com/rss", "feed"),
    ("HF trending(api)", "https://huggingface.co/api/models?sort=trendingScore&limit=20", "api"),
    ("HF 镜像 trending", "https://hf-mirror.com/api/models?sort=trendingScore&limit=20", "api"),
    ("GitHub Trending", "https://github.com/trending/python?since=daily", "html"),
]


@dataclass
class Result:
    name: str
    kind: str
    status: str
    detail: str
    newest: str = ""
    ms: int = 0


def probe(name: str, url: str, kind: str) -> Result:
    t0 = time.perf_counter()
    try:
        r = httpx.get(
            url, timeout=15, follow_redirects=True,
            headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
        )
    except Exception as e:
        return Result(name, kind, "FAIL", f"{type(e).__name__}: {str(e)[:40]}",
                      ms=int((time.perf_counter() - t0) * 1000))

    ms = int((time.perf_counter() - t0) * 1000)
    if r.status_code >= 400:
        return Result(name, kind, f"HTTP {r.status_code}", "请求被拒", ms=ms)

    body = r.text
    if kind == "feed" or body.lstrip().startswith("<?xml"):
        d = feedparser.parse(body)
        entries = d.entries or []
        if not entries:
            return Result(name, kind, "空 feed", f"{len(body)} 字节但无条目", ms=ms)
        newest = entries[0].get("published") or entries[0].get("updated") or ""
        return Result(name, "feed", "OK", f"{len(entries)} 条", newest[:19], ms)

    if kind == "api":
        try:
            data = r.json()
        except ValueError:
            return Result(name, kind, "非 JSON", body[:30], ms=ms)
        n = len(data) if isinstance(data, list) else len(data.get("models", []))
        return Result(name, "api", "OK", f"{n} 条", ms=ms)

    # html：只判断能不能拿到、像不像列表页，不做正文抽取（那要 trafilatura，慢）
    size = len(body)
    if size < 3000:
        return Result(name, kind, "页面过小", f"{size} 字节", ms=ms)
    has_article = "<article" in body or "article" in body[:20000]
    return Result(name, "html", "OK", f"{size // 1024} KB{' 含 article' if has_article else ''}", ms=ms)


def main() -> None:
    print(f"{'源':<20}{'类型':<7}{'状态':<12}{'详情':<20}{'最新条目':<20}{'耗时'}")
    print("-" * 92)
    ok = 0
    for name, url, kind in CANDIDATES:
        res = probe(name, url, kind)
        if res.status == "OK":
            ok += 1
        print(f"{res.name:<20}{res.kind:<7}{res.status:<12}{res.detail:<20}"
              f"{res.newest:<20}{res.ms}ms")
    print("-" * 92)
    print(f"可用 {ok} / {len(CANDIDATES)}")


if __name__ == "__main__":
    main()
