"""历史回填：用搜索 API 抓过去 N 天的内容，绕开 RSS 只给最近 20 条的限制。

为什么需要：源适配器只能拿到 feed 里的最近条目，往前拿不到。
而"只跑了几天、事件只有 5 个"这件事，本质上是历史太短，不是源不够。

流程：
    一组主题查询词 → 搜索 → 去重（url + 时间窗）→ 抓正文 → 抽取 → 入库
    之后由 merge / backfill 把它们变成事件

成本：搜索走免费额度；正文抓取免费；只有抽取花钱（约 ¥0.0016/条）。

    python scripts/backfill_history.py --dry                    # 只搜不落库
    python scripts/backfill_history.py --provider tavily        # 默认
    python scripts/backfill_history.py --days 7 --per-query 15
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import httpx  # noqa: E402

from app import config, db, extract, llm, prompts, search, sites  # noqa: E402
from app.normalize import normalize_url, simhash64, to_signed64  # noqa: E402

# 查询词按"工程视角"设计：要能搜出模型发布、开源、推理优化、基准评测这类内容。
# 单字"AI"之类会返回大量垃圾，不要用。
QUERIES: list[str] = [
    "开源大模型 发布 权重 参数",
    "大模型 推理 加速 优化 部署",
    "AI Agent 框架 开源",
    "多模态 模型 开源 发布",
    "大模型 基准 评测 benchmark 结果",
    "open source LLM release weights",
    "LLM inference optimization vLLM",
    "AI agent framework open source release",
]


def _fetch_body(url: str) -> str:
    """本地抓正文，不走付费兜底——回填是批量操作，兜底会把成本放大十倍。"""
    try:
        r = httpx.get(url, timeout=20, follow_redirects=True,
                      headers={"User-Agent": config.USER_AGENT,
                               "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
        if r.status_code >= 400:
            return ""
        return extract.extract_sync(r.text, url)
    except httpx.HTTPError:
        return ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="tavily", help="baidu / tavily / deepseek")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--per-query", type=int, default=15)
    ap.add_argument("--dry", action="store_true", help="只搜索与统计，不抓正文不抽取")
    ap.add_argument("--limit", type=int, default=0, help="最多入库多少条（0=不限）")
    args = ap.parse_args()

    cutoff = (datetime.now(UTC) - timedelta(days=args.days)).isoformat(timespec="seconds")
    provider = search.get_provider(args.provider)
    print(f"服务 {args.provider} · 窗口 {args.days} 天 · {len(QUERIES)} 个查询词\n")

    seen_urls: set[str] = set()
    candidates = []
    lost: dict[str, int] = {"无日期": 0, "太旧": 0, "重复": 0, "抓不到": 0, "无正文": 0}

    db.init_db()
    with db.session() as conn:
        for i, q in enumerate(QUERIES, 1):
            try:
                hits = provider.search(q, count=args.per_query, days=args.days)
            except Exception as e:
                print(f"  [{i}] {q[:28]} → 失败 {type(e).__name__}")
                continue
            kept = 0
            for h in hits:
                if not h.url:
                    continue
                key = normalize_url(h.url)
                if not key or key in seen_urls:
                    lost["重复"] += 1
                    continue
                if not h.published:
                    lost["无日期"] += 1
                    continue
                if sites.is_unfetchable(h.url):
                    lost["抓不到"] += 1
                    continue
                if h.published < cutoff:
                    lost["太旧"] += 1
                    continue
                if conn.execute("SELECT 1 FROM raw_item WHERE url_norm=? LIMIT 1",
                                (key,)).fetchone():
                    lost["重复"] += 1
                    continue
                seen_urls.add(key)
                candidates.append((h, key))
                kept += 1
            print(f"  [{i}] {q[:30]:<32} 返回 {len(hits):>2} → 可用 {kept}")

        print(f"\n候选 {len(candidates)} 条；丢弃："
              + "、".join(f"{k} {v}" for k, v in lost.items() if v))

        if args.dry or not candidates:
            print("（dry-run，未落库）")
            return

        if args.limit:
            candidates = candidates[: args.limit]

        now = datetime.now(UTC).isoformat(timespec="seconds")
        added = 0
        cost = 0.0
        for h, key in candidates:
            try:
                body = _fetch_body(h.url)
            except Exception:
                lost["无正文"] += 1
                continue
            if len(body) < 400:
                lost["无正文"] += 1
                continue
            try:
                parsed = llm.chat_json(
                    stage="extract",
                    system=prompts.SYSTEM_EXTRACT,
                    user=prompts.build_user_prompt(h.title, body, "history"),
                    note="history backfill",
                    conn=conn,
                )
                result = prompts.ExtractResult(**parsed.data)
                cost += parsed.cost
            except Exception:
                continue

            try:
                conn.execute(
                    """INSERT INTO raw_item
                       (source, external_id, url, url_norm, title, content, content_len,
                        content_quality, published_at, fetched_at, simhash, meta, status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    ("history", key, h.url, key, h.title, body[:20000], len(body),
                     "full", h.published, now,
                     to_signed64(simhash64(h.title + body)),
                     json.dumps({"site": sites.host_of(h.url)}, ensure_ascii=False),
                     "extracted"),
                )
            except Exception:
                continue
            raw_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
            conn.execute(
                """INSERT INTO extracted
                   (raw_id, topic, entities, key_claim, event_type, importance, relevance,
                    model, tokens_in, tokens_out, extracted_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (raw_id, result.topic, json.dumps(result.entities, ensure_ascii=False),
                 result.key_claim, result.event_type, result.importance, result.relevance,
                 config.DEEPSEEK_MODEL, parsed.tokens_in, parsed.tokens_out, now),
            )
            added += 1
            conn.commit()

        print(f"\n入库 {added} 条，抽取花费 ¥{cost:.4f}")
        print("下一步：python scripts/merge_events.py --apply 与 python scripts/backfill.py")


if __name__ == "__main__":
    main()
