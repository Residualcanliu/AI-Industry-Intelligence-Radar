"""
四源（实为多源）探测脚本 —— D1

目的：在动手建表之前，先用最小代价回答四个问题：
  1. 这个网络环境里，哪些源真的能拿到数据？（可达性）
  2. 每个源返回的真实字段是什么？日期是什么格式？
  3. 能不能做增量？游标该用什么字段？
  4. 单次抓取的延迟、体积、条目量，是否值得纳入管线？

输出：
  - 控制台：可读摘要
  - data/probe/report.json：机读报告
  - data/probe/<source>.raw：每个源的原始响应样本（截断），便于事后核对字段

用法：
  python scripts/probe_sources.py
  python scripts/probe_sources.py --only hn arxiv --limit 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import xml.etree.ElementTree as ET

import httpx

# Windows 控制台默认 GBK，强制 UTF-8 避免中文报错
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE = Path(__file__).resolve().parent.parent
OUT_DIR = BASE / "data" / "probe"
UA = "ai-radar-probe/0.1 (research; contact: local)"
HEADERS = {"User-Agent": UA, "Accept": "*/*"}

# ---------------------------------------------------------------- 数据模型


@dataclass
class ProbItem:
    """归一化后的条目，只保留管线真正需要的字段。"""

    external_id: str
    title: str
    url: str
    published_at: str | None  # ISO8601 (UTC)
    author: str | None = None
    body_len: int = 0  # 正文字符数，用来判断要不要二次抓取
    extra: dict = field(default_factory=dict)


@dataclass
class ProbeResult:
    source: str
    kind: str  # json_api / atom / rss
    url: str
    ok: bool = False
    status: int | None = None
    latency_ms: int = 0
    bytes: int = 0
    content_type: str = ""
    items: list[ProbItem] = field(default_factory=list)
    error: str = ""
    raw_fields: list[str] = field(default_factory=list)
    notes: str = ""


# ---------------------------------------------------------------- 解析工具

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "dc": "http://purl.org/dc/elements/1.1/",
    "content": "http://purl.org/rss/1.0/modules/content/",
}


def to_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_rfc822(s: str | None) -> str | None:
    """RSS 2.0 的 pubDate：'Mon, 07 Dec 2026 03:00:00 GMT'"""
    if not s:
        return None
    try:
        return to_iso(parsedate_to_datetime(s.strip()))
    except (TypeError, ValueError):
        return None


def parse_iso(s: str | None) -> str | None:
    """Atom 的 published/updated：'2026-12-07T03:00:00Z'"""
    if not s:
        return None
    try:
        return to_iso(datetime.fromisoformat(s.strip().replace("Z", "+00:00")))
    except ValueError:
        return None


def parse_unix(v) -> str | None:
    if v is None:
        return None
    try:
        return to_iso(datetime.fromtimestamp(float(v), tz=timezone.utc))
    except (TypeError, ValueError, OSError):
        return None


def text_of(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return "".join(el.itertext()).strip()


def strip_html(s: str, limit: int = 4000) -> str:
    """粗去标签，只用于统计长度，不用于入库正文。"""
    import re

    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def parse_feed(xml_bytes: bytes) -> tuple[list[ProbItem], list[str]]:
    """同时兼容 RSS 2.0 与 Atom，返回条目和观察到的字段名。"""
    root = ET.fromstring(xml_bytes)
    items: list[ProbItem] = []
    fields: set[str] = set()

    # Atom
    entries = root.findall("atom:entry", NS)
    if not entries:
        entries = root.findall(".//atom:entry", NS)
    for e in entries:
        fields.update(c.tag.split("}")[-1] for c in e)
        link_el = e.find("atom:link", NS)
        url = link_el.get("href") if link_el is not None else ""
        body = text_of(e.find("atom:content", NS)) or text_of(e.find("atom:summary", NS))
        items.append(
            ProbItem(
                external_id=text_of(e.find("atom:id", NS)),
                title=text_of(e.find("atom:title", NS)),
                url=url,
                published_at=parse_iso(text_of(e.find("atom:published", NS)))
                or parse_iso(text_of(e.find("atom:updated", NS))),
                body_len=len(strip_html(body)),
                extra={"updated": text_of(e.find("atom:updated", NS))},
            )
        )

    # RSS 2.0
    rss_items = root.findall(".//item")
    for it in rss_items:
        for child in it:
            fields.add(child.tag.split("}")[-1])
        body = text_of(it.find("content:encoded", NS)) or text_of(
            it.find("description")
        )
        items.append(
            ProbItem(
                external_id=text_of(it.find("guid")) or text_of(it.find("link")),
                title=text_of(it.find("title")),
                url=text_of(it.find("link")),
                published_at=parse_rfc822(text_of(it.find("pubDate")))
                or parse_iso(text_of(it.find("dc:date", NS))),
                author=text_of(it.find("author")) or text_of(it.find("dc:creator", NS)) or None,
                body_len=len(strip_html(body)),
                extra={"categories": [c.text for c in it.findall("category") if c.text]},
            )
        )

    return items, sorted(fields)


# ---------------------------------------------------------------- 各源探测


async def probe_hn(client: httpx.AsyncClient, limit: int) -> ProbeResult:
    """Hacker News：Firebase 只读 API，无鉴权、无限流文档。
    两个接口：maxitem 拿当前最大 ID，item/<id> 拿单条。
    增量策略：id 单调递增，用 id > last_id 扫描；官方另有 newstories 列表。"""
    url = "https://hacker-news.firebaseio.com/v0/newstories.json"
    r = await client.get(url)
    ids = r.json()[:limit]
    items = []
    total_bytes = len(r.content)
    last_keys: list[str] = []
    for i in ids:
        ir = await client.get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json")
        total_bytes += len(ir.content)
        d = ir.json() or {}
        last_keys = list(d.keys())
        items.append(
            ProbItem(
                external_id=str(d.get("id")),
                title=d.get("title", ""),
                url=d.get("url") or f"https://news.ycombinator.com/item?id={d.get('id')}",
                published_at=parse_unix(d.get("time")),
                author=d.get("by"),
                body_len=len(d.get("text") or ""),
                extra={
                    "score": d.get("score"),
                    "comments": d.get("descendants"),
                    "type": d.get("type"),
                },
            )
        )
    return ProbeResult(
        source="hn",
        kind="json_api",
        url=url,
        ok=True,
        status=r.status_code,
        bytes=total_bytes,
        items=items,
        raw_fields=last_keys,
        notes="需二次请求 item/<id>；无正文（外链需另外抓取），score 可作重要性先验",
    )


async def probe_arxiv(client: httpx.AsyncClient, limit: int) -> ProbeResult:
    """arXiv Atom API。官方要求请求间隔 >=3s，必须串行且带 UA。"""
    url = (
        "http://export.arxiv.org/api/query?"
        "search_query=cat:cs.AI+OR+cat:cs.CL+OR+cat:cs.LG"
        "&sortBy=submittedDate&sortOrder=descending&max_results=%d" % limit
    )
    r = await client.get(url)
    xml_bytes = r.content
    items, fields = parse_feed(xml_bytes)
    return ProbeResult(
        source="arxiv",
        kind="atom",
        url=url,
        ok=True,
        status=r.status_code,
        bytes=len(xml_bytes),
        items=items[:limit],
        raw_fields=fields,
        notes="published 与 updated 可能因论文改版而变动，去重应以 arxiv id 为准",
    )


async def probe_feed(client: httpx.AsyncClient, name: str, url: str, note: str) -> ProbeResult:
    r = await client.get(url)
    items, fields = parse_feed(r.content)
    return ProbeResult(
        source=name,
        kind="rss" if "<rss" in r.text[:500].lower() else "atom",
        url=url,
        ok=True,
        status=r.status_code,
        bytes=len(r.content),
        items=items,
        raw_fields=fields,
        notes=note,
    )


# 源注册表。known_blocked 里的源在本机网络不可达，保留记录但不作为主力。
SOURCES = {
    "hn": ("json_api", "Hacker News 官方 API"),
    "arxiv": ("atom", "arXiv Atom API"),
    "qbitai": ("rss", "量子位 RSS（中文）"),
    "infoq": ("rss", "InfoQ 中文 RSS"),
    "solidot": ("rss", "Solidot RSS（中文科技）"),
    "hf_mirror": ("rss", "HuggingFace Blog（hf-mirror 镜像）"),
    "openai": ("atom", "OpenAI Blog RSS"),
}

FEEDS = {
    "qbitai": ("https://www.qbitai.com/feed", "中文 AI 媒体，量大，适合做事件簇的'多源'侧"),
    "infoq": ("https://www.infoq.cn/feed", "偏工程实践，事件密度低但可信度高"),
    "solidot": ("https://www.solidot.org/index.rss", "科技新闻聚合，适合补充非 AI 话题边界"),
    "hf_mirror": ("https://hf-mirror.com/blog/feed.xml", "huggingface.co 直连不可达，镜像可用"),
    "openai": ("https://openai.com/blog/rss.xml", "官方一手源，体积大（约 800KB），需限制解析"),
}

KNOWN_BLOCKED = [
    ("reddit.com", "502 ProxyError", "JSON/RSS 全部不可达，需换中文源或 Search API 兜底"),
    ("huggingface.co", "502 ProxyError", "直连不可达，改用 hf-mirror.com 镜像"),
    ("news.ycombinator.com", "502 ProxyError", "网页与 RSS 不可达，但 firebaseio API 可用"),
    ("github.com/trending", "ReadTimeout", "HTML 页超时，GitHub Trending 需改用 Search API 或 Fetch"),
]


async def run(only: list[str] | None, limit: int, timeout: float) -> list[ProbeResult]:
    results: list[ProbeResult] = []
    async with httpx.AsyncClient(
        headers=HEADERS, timeout=timeout, follow_redirects=True
    ) as client:
        for name in SOURCES:
            if only and name not in only:
                continue
            t0 = time.perf_counter()
            try:
                if name == "hn":
                    res = await probe_hn(client, limit)
                elif name == "arxiv":
                    res = await probe_arxiv(client, limit)
                else:
                    url, note = FEEDS[name]
                    res = await probe_feed(client, name, url, note)
            except Exception as e:  # noqa: BLE001
                res = ProbeResult(
                    source=name,
                    kind=SOURCES[name][0],
                    url=FEEDS.get(name, ("",))[0],
                    ok=False,
                    error=f"{type(e).__name__}: {e}",
                )
            res.latency_ms = int((time.perf_counter() - t0) * 1000)
            results.append(res)

            # 落盘原始样本，便于事后核对字段
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            if res.ok and res.items:
                sample = json.dumps(
                    [asdict(i) for i in res.items[:3]], ensure_ascii=False, indent=2
                )
                (OUT_DIR / f"{name}.sample.json").write_text(sample, encoding="utf-8")

            # arXiv 官方要求 3s 间隔
            if name == "arxiv":
                await asyncio.sleep(3.0)

    return results


def summarize(results: list[ProbeResult]) -> None:
    print("\n" + "=" * 78)
    print("可达性与基础指标")
    print("=" * 78)
    print(f"{'源':<12}{'状态':<8}{'延迟':>7}{'体积':>10}{'条目':>6}  说明")
    for r in results:
        state = "OK" if r.ok else "FAIL"
        print(
            f"{r.source:<12}{state:<8}{r.latency_ms:>6}ms{r.bytes:>9}B{len(r.items):>6}  "
            f"{(r.notes or r.error)[:38]}"
        )

    print("\n" + "=" * 78)
    print("字段与增量可行性")
    print("=" * 78)
    for r in results:
        if not r.ok:
            continue
        times = [i.published_at for i in r.items if i.published_at]
        ids = [i.external_id for i in r.items if i.external_id]
        print(f"\n[{r.source}] kind={r.kind}  字段={','.join(r.raw_fields[:12])}")
        if times:
            print(f"  时间跨度: {min(times)}  ->  {max(times)}  (共 {len(times)}/{len(r.items)} 条有时间戳)")
        else:
            print("  时间跨度: 无可用时间戳 —— 需要改用 ID 游标或去重键")
        if ids:
            print(f"  ID 样本: {ids[0][:60]}")
            print(f"  唯一性: {len(set(ids))}/{len(ids)}")
        sample = r.items[0]
        print(f"  首条: {sample.title[:56]}")
        print(f"        body_len={sample.body_len}  author={sample.author}  extra={sample.extra}")

    print("\n" + "=" * 78)
    print("已知不可达（本机网络）")
    print("=" * 78)
    for host, err, note in KNOWN_BLOCKED:
        print(f"{host:<24}{err:<18}{note}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="只探测指定源")
    ap.add_argument("--limit", type=int, default=5, help="每源取样条数")
    ap.add_argument("--timeout", type=float, default=20.0)
    args = ap.parse_args()

    t0 = time.perf_counter()
    results = await run(args.only, args.limit, args.timeout)
    summarize(results)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "probed_at": to_iso(datetime.now(timezone.utc)),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "results": [
            {
                **{k: v for k, v in asdict(r).items() if k != "items"},
                "item_count": len(r.items),
                "first_item": asdict(r.items[0]) if r.items else None,
            }
            for r in results
        ],
        "known_blocked": [
            {"host": h, "error": e, "note": n} for h, e, n in KNOWN_BLOCKED
        ],
    }
    (OUT_DIR / "report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n报告已写入: {OUT_DIR / 'report.json'}")
    print(f"总耗时: {payload['elapsed_s']}s")


if __name__ == "__main__":
    asyncio.run(main())
