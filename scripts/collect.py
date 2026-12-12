"""一次性采集脚本（D2 的核心产出）。

流程：拉列表 → 规范化 URL → 查同源重复 → 补正文 → 校验 → 内容指纹去重 → 入库 → 推进游标

跑法：
    python scripts/collect.py                 # 全部源
    python scripts/collect.py --only hn qbitai --limit 10
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from pydantic import ValidationError  # noqa: E402

from app import db, extract, official  # noqa: E402
from app.fetcher import Fetcher  # noqa: E402
from app.models import FetchedItem, RawItemIn  # noqa: E402
from app.normalize import (  # noqa: E402
    fix_timestamp,
    normalize_url,
    simhash64,
    to_signed64,
)
from app.sources import SourceAdapter, build_adapters  # noqa: E402

STAT_KEYS = [
    "fetched", "skip_same", "cross_dup", "takeover", "inserted",
    "body_ok", "body_fail", "ts_fixed", "rejected_old", "invalid",
]


def _new_stats() -> dict[str, int]:
    return {k: 0 for k in STAT_KEYS}


async def _fill_bodies(fetcher: Fetcher, items: list[FetchedItem]) -> None:
    """只为通过 URL 去重的条目抓正文，避免重复下载同一篇文章。"""

    async def one(it: FetchedItem) -> bool:
        old_len = len(it.content or "")
        try:
            resp = await fetcher.get(it.url)
            if resp.status_code >= 400:
                return False
            text = await extract.extract_main_text(resp.text, it.url)
        except Exception:
            return False
        if len(text) > old_len:
            it.content = text
            it.content_quality = extract.quality_of(text, old_len)
            return True
        return False

    results = await asyncio.gather(*(one(i) for i in items))
    return sum(1 for r in results if r)


def _insert(conn, item: FetchedItem, stats: dict[str, int]) -> None:
    url_norm = normalize_url(item.url)
    ts, fixed_here, action = fix_timestamp(item.published_at)
    # 适配器已经做过一次校正（游标也用它算的），这里只做兜底与"过旧"判定
    fixed = item.ts_fixed or fixed_here

    if action == "reject":
        stats["rejected_old"] += 1
        return

    try:
        v = RawItemIn(
            source=item.source,
            external_id=item.external_id,
            url=item.url,
            title=item.title,
            published_at=ts,
            content=(item.content or None),
        )
    except ValidationError:
        stats["invalid"] += 1
        return

    fingerprint = simhash64(f"{v.title}\n{v.content or ''}")

    # 第一层：URL 完全相同；第二层：内容指纹相近
    dup = db.find_duplicate(conn, url_norm, fingerprint)
    dup_of: int | None = None
    demote_id: int | None = None
    status = "new"
    if dup:
        dup_id, _how = dup
        row = conn.execute(
            "SELECT source, url, content_len, status FROM raw_item WHERE id = ?",
            (dup_id,),
        ).fetchone()
        if row and row["source"] == v.source:
            stats["skip_same"] += 1
            return

        # 跨源同 URL：谁做主条目不能看谁先到。
        # HN 的帖子链接直指原文，社区帖常常比官方 feed 早十几秒，
        # 按"先到者胜"会把官方原文降级成 dup，库里只剩短帖。
        if row and official.prefer_new(
            v.url, len(v.content or ""), row["url"], row["content_len"] or 0,
            v.source, row["source"],
        ):
            status = "new"
            stats["takeover"] += 1
            # 旧条目若还没被抽取，就把关系反过来；已抽取的不动，避免影响已有事件
            if row["status"] == "new":
                demote_id = dup_id
        else:
            # 跨源重复仍有价值：它说明"同一件事被多家报道"，事件聚类要用这个信号
            dup_of = dup_id
            status = "dup"
            stats["cross_dup"] += 1

    try:
        conn.execute(
            """
            INSERT INTO raw_item
              (source, external_id, url, url_norm, title, content, content_len,
               content_quality, published_at, ts_fixed, fetched_at, simhash, meta, dup_of, status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                v.source, v.external_id, v.url, url_norm, v.title, v.content,
                len(v.content or ""), item.content_quality,
                ts.isoformat(timespec="seconds") if ts else None,
                1 if fixed else 0,
                datetime.now(UTC).isoformat(timespec="seconds"),
                to_signed64(fingerprint),
                json.dumps(item.extra, ensure_ascii=False) if item.extra else None,
                dup_of,
                status,
            ),
        )
    except Exception as e:  # UNIQUE(source, external_id) 冲突等
        if "UNIQUE" in str(e):
            stats["skip_same"] += 1
            return
        raise

    if demote_id is not None:
        new_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "UPDATE raw_item SET status = 'dup', dup_of = ? WHERE id = ?",
            (new_id, demote_id),
        )

    stats["inserted"] += 1
    if fixed:
        stats["ts_fixed"] += 1


def _known_fn(conn, source: str):
    """判断某个 external_id 是否已入库。

    下推到适配器层的意义：HN 这类 N+1 接口可以在**发详情请求之前**
    就跳过已知条目，而不是先抓回来再靠 UNIQUE 约束拦掉。
    """

    def known(external_id: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM raw_item WHERE source = ? AND external_id = ? LIMIT 1",
            (source, external_id),
        ).fetchone()
        return row is not None

    return known


async def _run_source(
    adapter: SourceAdapter,
    fetcher: Fetcher,
    conn,
    limit: int | None,
) -> dict[str, int]:
    stats = _new_stats()
    cursor = db.get_cursor(conn, adapter.name)

    try:
        items, new_cursor = await adapter.fetch(
            fetcher, cursor, known=_known_fn(conn, adapter.name)
        )
    except Exception as e:  # 一个源挂掉不该影响其他源
        conn.commit()
        db.save_cursor(conn, adapter.name, None, ok=False, error=f"{type(e).__name__}: {e}")
        conn.commit()
        stats["fetched"] = -1
        print(f"  [失败] {adapter.name}: {type(e).__name__}: {e}")
        return stats

    if limit:
        items = items[:limit]
    stats["fetched"] = len(items)

    # 先按 URL 去掉同源重复，剩下的才值得抓正文
    candidates: list[FetchedItem] = []
    for it in items:
        url_norm = normalize_url(it.url)
        dup = db.find_duplicate(conn, url_norm, None)
        if dup:
            row = conn.execute(
                "SELECT source FROM raw_item WHERE id = ?", (dup[0],)
            ).fetchone()
            if row and row["source"] == it.source:
                stats["skip_same"] += 1
                continue
        candidates.append(it)

    if adapter.needs_body and candidates:
        ok = await _fill_bodies(fetcher, candidates)
        stats["body_ok"] = ok
        stats["body_fail"] = len(candidates) - ok

    for it in candidates:
        _insert(conn, it, stats)

    conn.commit()
    db.save_cursor(conn, adapter.name, new_cursor, ok=True, added=stats["inserted"])
    conn.commit()
    return stats


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="只跑指定源")
    ap.add_argument("--limit", type=int, default=None, help="每源最多处理条数（冒烟用）")
    args = ap.parse_args()

    db.init_db()
    print(f"数据库: {db.config.DB_PATH}")

    adapters = [a for a in build_adapters() if not args.only or a.name in args.only]
    rows: list[tuple[str, dict[str, int]]] = []

    async with Fetcher() as fetcher:
        with db.session() as conn:
            for adapter in adapters:
                print(f"  采集 {adapter.name} ...")
                stats = await _run_source(adapter, fetcher, conn, args.limit)
                rows.append((adapter.name, stats))

        header = ["源", "抓取", "同源重复", "跨源重复", "入库", "正文成功", "正文失败", "时区校正", "过旧丢弃"]
        keys = ["fetched", "skip_same", "cross_dup", "takeover", "inserted",
                "body_ok", "body_fail", "ts_fixed", "rejected_old"]
        print("\n" + "  ".join(f"{h:<8}" for h in header))
        print("-" * 88)
        totals = _new_stats()
        for name, st in rows:
            if st["fetched"] == -1:
                print(f"{name:<8}  失败")
                continue
            print(f"{name:<8}" + "  ".join(f"{str(st[k]):<8}" for k in keys))
            for k in STAT_KEYS:
                totals[k] += st[k]

        with db.session() as conn:
            total = conn.execute("SELECT COUNT(*) c FROM raw_item").fetchone()["c"]
            by_src = conn.execute(
                "SELECT source, COUNT(*) c FROM raw_item GROUP BY source ORDER BY c DESC"
            ).fetchall()
            quality = conn.execute(
                "SELECT content_quality, COUNT(*) c FROM raw_item GROUP BY content_quality"
            ).fetchall()

        print("-" * 88)
        print(f"本轮合计: 抓取 {totals['fetched']} / 入库 {totals['inserted']} "
              f"/ 同源重复 {totals['skip_same']} / 跨源重复 {totals['cross_dup']}"
              f" / 官方顶替 {totals.get('takeover', 0)}")
        print(f"HTTP 请求 {fetcher.stats['requests']} 次, 重试 {fetcher.stats['retries']} 次, 失败 {fetcher.stats['failed']} 次")
        print(f"\n库存总量: {total} 条")
        print("  按源: " + ", ".join(f"{r['source']}={r['c']}" for r in by_src))
        print("  按质量: " + ", ".join(f"{r['content_quality']}={r['c']}" for r in quality))
        if totals["fetched"] > 0:
            rate = totals["skip_same"] / totals["fetched"]
            print(f"  同源重复率: {rate:.1%}")


if __name__ == "__main__":
    asyncio.run(main())
    extract.shutdown()
