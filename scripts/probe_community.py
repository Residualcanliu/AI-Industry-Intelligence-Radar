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

from app import config  # noqa: E402

# 走和管线一致的客户端设置：浏览器 UA + 强制 IPv4。
# 之前这个脚本自带 bot UA、也没绑 IPv4，测出来的结果和生产链路不是一回事，
# 差点据此误判"掘金在机房不可用"。
TRANSPORT = httpx.HTTPTransport(local_address="0.0.0.0") if config.FORCE_IPV4 else None


def _get(url: str, headers: dict) -> httpx.Response:
    """顶层 httpx.get() 不接受 transport，必须用 Client 才能绑定 IPv4。"""
    with httpx.Client(transport=TRANSPORT, follow_redirects=True, timeout=15) as client:
        return client.get(url, headers=headers)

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
    headers = {
        "User-Agent": config.USER_AGENT,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept": "application/rss+xml,application/xml,text/xml,text/html,*/*;q=0.8",
    }
    try:
        r = _get(url, headers)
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
