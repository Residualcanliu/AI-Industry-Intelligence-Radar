"""探测工程师社区的可达源：优先 RSS/JSON，不抓 HTML。

背景：知乎专栏、Reddit 抓 HTML 都不行（403 / 不通），
但它们有结构化入口。这里逐个测，能用才加。

    python scripts/probe_community.py
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import feedparser  # noqa: E402
import httpx  # noqa: E402

UA = "Mozilla/5.0 (compatible; ai-radar/0.1)"
JSON_UA = "ai-radar/0.1 (by /u/ai_radar_bot)"

CANDIDATES = [
    # (名称, url, 类型)
    ("V2EX 全站", "https://www.v2ex.com/index.xml", "feed"),
    ("V2EX 技术", "https://www.v2ex.com/feed/tab/tech.xml", "feed"),
    ("掘金 前端/后端", "https://juejin.cn/rss", "feed"),
    ("Reddit LocalLLaMA json", "https://www.reddit.com/r/LocalLLaMA/hot.json?limit=25", "json"),
    ("Reddit LocalLLaMA rss", "https://www.reddit.com/r/LocalLLaMA/.rss", "feed"),
    ("old.reddit rss", "https://old.reddit.com/r/LocalLLaMA/.rss", "feed"),
    ("RSSHub 知乎热榜", "https://rsshub.app/zhihu/hotlist", "feed"),
    ("RSSHub 知乎日报", "https://rsshub.app/zhihu/daily", "feed"),
    ("Hacker News 已有", "https://hnrss.org/frontpage", "feed"),
    ("机器之心", "https://www.jiqizhixin.com/rss", "feed"),
]

for name, url, kind in CANDIDATES:
    headers = {"User-Agent": JSON_UA if kind == "json" else UA,
               "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    try:
        r = httpx.get(url, timeout=15, follow_redirects=True, headers=headers)
    except Exception as e:
        print(f"{name:<24} 失败  {type(e).__name__}: {str(e)[:34]}")
        continue

    if r.status_code >= 400:
        print(f"{name:<24} HTTP {r.status_code}")
        continue

    if kind == "json":
        try:
            data = r.json()
            items = data.get("data", {}).get("children", [])
            if items:
                first = items[0]["data"]
                print(f"{name:<24} OK  {len(items)} 条  首条：{first.get('title','')[:34]}")
            else:
                print(f"{name:<24} JSON 无 children")
        except ValueError:
            print(f"{name:<24} 非 JSON（{len(r.text)} 字节）")
        continue

    d = feedparser.parse(r.text)
    n = len(d.entries or [])
    if n:
        e = d.entries[0]
        ts = e.get("published") or e.get("updated") or ""
        print(f"{name:<24} OK  {n:>2} 条  最新 {ts[:16]}  {e.get('title','')[:30]}")
    else:
        print(f"{name:<24} 非 feed（{len(r.text)} 字节）")
