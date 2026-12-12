"""修复历史上被错误降级的官方条目。

问题：跨源同 URL 时旧逻辑"先到者胜"。HN 这类社区帖的链接直指原文，
常常比官方 feed 早几十秒入库，于是官方条目被标成 dup、不进抽取。
结果库里只剩社区短帖，重要度判成 2 分，过不了准入线，事件建不出来。
GPT-6.3 Astra 就是这样丢的。

采集侧已改（official.prefer_new），但游标会跳过已见条目，
所以存量要单独洗一次：把"官方源却标着 dup"的条目重新评一遍，
必要时升回主条目，并把正文补抓回来。

    python scripts/split_official_dups.py --dry
    python scripts/split_official_dups.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import httpx  # noqa: E402

from app import db, extract  # noqa: E402
from app.official import OFFICIAL_SOURCES, prefer_new  # noqa: E402

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MIN_BODY = 400


def fetch_body(url: str) -> str:
    try:
        r = httpx.get(url, timeout=25, follow_redirects=True,
                      headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
        if r.status_code < 400:
            return extract.extract_sync(r.text, url)
    except httpx.HTTPError:
        pass
    return ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        rows = conn.execute(
            f"""SELECT r.id, r.source, r.title, r.url, r.content, r.content_len,
                       r.dup_of, p.source AS p_source, p.url AS p_url,
                       p.content_len AS p_len, p.status AS p_status
                FROM raw_item r JOIN raw_item p ON p.id = r.dup_of
                WHERE r.source IN ({",".join("?" * len(OFFICIAL_SOURCES))})
                  AND r.status = 'dup'""",
            tuple(OFFICIAL_SOURCES),
        ).fetchall()

        print(f"官方源但标着 dup 的条目：{len(rows)} 条\n")
        promote = []
        for r in rows:
            if not prefer_new(r["url"], r["content_len"] or 0, r["p_url"],
                              r["p_len"] or 0, r["source"], r["p_source"]):
                continue
            promote.append(r)

        if not promote:
            print("无需处理。")
            return

        print(f"应升为主条目：{len(promote)} 条")
        for r in promote:
            flag = ""
            body = ""
            if (r["content_len"] or 0) < MIN_BODY:
                if args.dry:
                    flag = "（正文不足，需补抓）"
                else:
                    body = fetch_body(r["url"])
                    flag = f"（补抓正文 {len(body)} 字）"
            print(f"  #{r['id']} [{r['source']}] {r['title'][:42]}"
                  f"  对 #{r['dup_of']} [{r['p_source']}] {flag}")

            if args.dry:
                continue

            if body:
                conn.execute(
                    "UPDATE raw_item SET content = ?, content_len = ? WHERE id = ?",
                    (body, len(body), r["id"]),
                )
            conn.execute(
                "UPDATE raw_item SET status = 'new', dup_of = NULL WHERE id = ?",
                (r["id"],),
            )
            # 父条目若还没被抽取，就让位；已抽取的不动，免得影响已有事件
            if r["p_status"] == "new":
                conn.execute(
                    "UPDATE raw_item SET status = 'dup', dup_of = ? WHERE id = ?",
                    (r["id"], r["dup_of"]),
                )
        conn.commit()
        print(f"\n已处理 {len(promote)} 条，接下来跑 extract 与 embed。")

    if not args.dry:
        print("  ./.venv/bin/python scripts/extract.py")
        print("  ./.venv/bin/python scripts/embed_all.py")


if __name__ == "__main__":
    main()
