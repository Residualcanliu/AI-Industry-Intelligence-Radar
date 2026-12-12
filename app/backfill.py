"""主动补源（backfill）。

D4 的结论：源之间几乎不重叠，被动等"同一事件被多家报道"的命中率只有 0.8%。
所以流程反过来——先由一条报道确定一个事件，再主动去搜谁还报道了它。

判定用三档，不是二分类：

    same_event    同一主体 + 同一动作 + 同一批次  → 并入事件卡，成为"多源报道"
    same_thread   同一主体的另一次动作 / 后续进展 → 单独入库，只挂在同一条线索上
    unrelated     不同主体 / 只是同趋势           → 丢弃

加中间这一档，是为了解决一个真实错误：Gemini Robotics 2.0 与 2.5 相隔 25 天，
二分类会把它们并进同一张事件卡，让"5 家报道"这句话失真。三档之后，
"另一次发布"进线索时间线，不进事件卡。

顺序上刻意做了成本优化：搜索 → 便宜的标题级判断 → 抓正文（免费）→ 正文级终审 → 抽取。
把贵的步骤放在便宜的筛子后面。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from . import config, embed, ledger, llm, prompts, sites, threads, timeutil
from . import deepseek_tools as tools
from .normalize import normalize_url, simhash64, to_signed64

BAD_HOSTS = (
    "facebook.com", "twitter.com", "x.com", "youtube.com", "instagram.com",
    "linkedin.com", "pinterest.com", "tiktok.com", "reddit.com",
)
# 非报道类页面：包索引、文档站。它们不是"谁报道了这件事"，混进来会稀释来源数
BAD_SITES = ("pypi.org", "npmjs.com", "pypi", "crates.io", "docs.")
MIN_BODY = 600  # 低于这个长度的多半是微博、只有标题的聚合页
MAX_STORE = 20000  # 存正文时截断。18 万字的"新闻合集页"没有价值，且会撑爆库


def _title_key(title: str) -> set[str]:
    """标题的字符三元组集合，用来识别"同一篇稿子换个标题转载"。"""
    t = "".join((title or "").split())
    return {t[i : i + 3] for i in range(max(0, len(t) - 2))} or {t}


def _is_near_dup(title: str, body: str, seen: list[tuple[set[str], int]]) -> bool:
    """同一事件内再去一层重。

    转载稿的标题可能被改（加前缀、换措辞），所以标题三元组用 Jaccard 0.7 判定；
    正文则用 SimHash 汉明距离（转载会删改，阈值放到 8）。
    """
    key = _title_key(title)
    fp = simhash64(title + body[:2000])
    for other_key, other_fp in seen:
        inter = len(key & other_key)
        union = len(key | other_key) or 1
        if inter / union >= 0.7:
            return True
        diff = bin((to_signed64(fp) & 0xFFFFFFFFFFFFFFFF)
                   ^ (to_signed64(other_fp) & 0xFFFFFFFFFFFFFFFF)).count("1")
        if diff <= 8:
            return True
    return False


@dataclass
class BackfillStats:
    seeds: int = 0
    searched: int = 0
    candidates: int = 0
    same_event: int = 0
    same_thread: int = 0
    body_rejected: int = 0
    duplicate: int = 0
    inserted_event: int = 0
    inserted_thread: int = 0
    merged_into_existing: int = 0


def _seed_text(row) -> str:
    return f"{row['topic']}｜{row['key_claim']}"


def _query_for(row) -> str:
    """用主题 + 实体拼查询词。DeepSeek 要求 1–128 字符。"""
    entities = json.loads(row["entities"] or "[]")
    parts = [row["topic"] or row["title"]]
    parts += [str(e) for e in entities[:2]]
    q = " ".join(p for p in parts if p)
    return q[:120]


@dataclass
class _Hit:
    """把 app.search 的 Hit 适配成补源流程原本认识的字段形状。"""

    url: str
    title: str
    summary: str = ""
    snippet: str = ""
    site_name: str = ""
    published: str | None = None
    authority: int = 0


def search_hits(query: str, count: int = 8, *, conn=None, note: str = "") -> list:
    """统一走 app.search 的 provider 层，失败时回退到 DeepSeek。

    为什么要这一层：补源一天要搜 15–30 次，走 DeepSeek 是 ¥0.005/次；
    换成百度（每天 50 次免费）后这块归零。但百度可能抽风，
    所以保留 DeepSeek 作为兜底，不让一次失败断掉整轮补源。
    """
    from . import search as search_layer

    try:
        provider = search_layer.get_provider()
        raw = provider.search(query, count=count)
        if raw:
            return [
                _Hit(
                    url=h.url,
                    title=h.title,
                    summary=h.snippet,
                    snippet=h.snippet,
                    site_name=h.site or sites.host_of(h.url),
                    published=h.published,
                )
                for h in raw
            ]
    except Exception as e:  # 换服务商失败不该中断补源
        print(f"    {type(e).__name__}，回退 DeepSeek 搜索")

    return tools.search(query, count=count, note=note, conn=conn)


def judge_relation(seed_text: str, candidate_text: str, *, ref_id=None, conn=None):
    """返回 RelationResult：same_event / same_thread / unrelated。"""
    res = llm.chat_json(
        stage="judge",
        system=prompts.JUDGE_RELATION_SYSTEM,
        user=f"【种子事件】\n{seed_text}\n\n【候选报道】\n{candidate_text}",
        max_tokens=160,
        ref_id=ref_id,
        note="backfill judge",
        conn=conn,
    )
    return prompts.RelationResult(**res.data)


def _fetch_body(url: str, *, conn=None) -> str:
    """本地抓正文，失败再降级到 DeepSeek Fetch（按次计费，只在必要时用）。"""
    # 已知抓不到的站点直接放弃：付费兜底对它们同样无效，测过
    if sites.is_unfetchable(url):
        return ""
    try:
        resp = httpx.get(
            url,
            timeout=20,
            follow_redirects=True,
            headers={"User-Agent": config.USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
        )
        if resp.status_code < 400:
            from .extract import extract_sync

            text = extract_sync(resp.text, url)
            if len(text) >= 200:
                return text
    except httpx.HTTPError:
        pass
    # 本地抽不出来（JS 渲染页、反爬页），才走付费兜底
    return tools.fetch_markdown(url, note="backfill fallback", conn=conn)


def pick_seeds(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """挑种子：重要度高、相关度高、还没进过事件。"""
    return conn.execute(
        """
        SELECT e.raw_id, e.topic, e.entities, e.key_claim, e.importance, e.relevance,
               e.thread_key, r.title, r.source, r.published_at, r.url_norm
        FROM extracted e
        JOIN raw_item r ON r.id = e.raw_id
        WHERE r.status = 'extracted'
          AND e.relevance >= 0.5
          AND e.importance >= 3
          AND e.raw_id NOT IN (SELECT raw_id FROM event_item)
        -- 论文降权：单篇 arXiv 论文极少有媒体跟进，补源往往一条都搜不到，
        -- 却因为 importance 打 4-5 分长期占据种子榜前列。
        -- 实测 15 个种子全是论文时，117 个候选里 0 条判为同事件，整轮补源空转。
        ORDER BY (e.importance * 2 + e.relevance
                  + CASE WHEN r.source = 'arxiv' THEN -6 ELSE 0 END) DESC,
                 r.published_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def _store(conn, hit, body: str, relation: str, now: str, event_id: int | None) -> bool:
    """入库一条补源条目。only same_event 会挂到事件卡上。"""
    url_norm = normalize_url(hit.url)
    try:
        parsed = llm.chat_json(
            stage="extract",
            system=prompts.SYSTEM_EXTRACT,
            user=prompts.build_user_prompt(hit.title, body, "backfill"),
            note="backfill extract",
            conn=conn,
        )
        result = prompts.ExtractResult(**parsed.data)
    except Exception as e:
        print(f"    抽取失败 {hit.url[:50]}: {type(e).__name__}")
        return False

    status = "clustered" if relation == "same_event" else "threaded"
    try:
        conn.execute(
            """INSERT INTO raw_item
               (source, external_id, url, url_norm, title, content, content_len,
                content_quality, published_at, fetched_at, simhash, meta, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "backfill", url_norm, hit.url, url_norm, hit.title, body, len(body),
                "full", timeutil.to_utc_iso(hit.published), now,
                to_signed64(simhash64(hit.title + body)),
                json.dumps({"site": hit.site_name, "authority": hit.authority,
                            "relation": relation}, ensure_ascii=False),
                status,
            ),
        )
    except sqlite3.IntegrityError:
        return False
    raw_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

    conn.execute(
        """INSERT INTO extracted
           (raw_id, topic, entities, key_claim, event_type, importance, relevance,
            thread_key, model, tokens_in, tokens_out, extracted_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            raw_id, result.topic, json.dumps(result.entities, ensure_ascii=False),
            result.key_claim, result.event_type, result.importance, result.relevance,
            threads.thread_key_of(result.entities, result.topic),
            config.DEEPSEEK_MODEL, parsed.tokens_in, parsed.tokens_out, now,
        ),
    )
    if relation == "same_event" and event_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO event_item (event_id, raw_id) VALUES (?,?)",
            (event_id, raw_id),
        )
    return True


def backfill_one(conn: sqlite3.Connection, seed, stats: BackfillStats, max_candidates: int = 8) -> None:
    stats.seeds += 1

    # 建事件之前先问一次"这件事是不是已经在库里了"。
    # 为什么必须在这里做，而不是只靠批量跑一次 merge：
    # 同一批 12 个种子里可能有好几条讲同一件事（MiniMax M4 出现 4 次），
    # 批量 merge 跑的时候这些事件还不存在，只有在逐个建事件时才拦得住。
    from . import merge as merge_mod

    try:
        ctx = merge_mod.load_context(conn)
        decision = merge_mod.evaluate(conn, ctx, seed)
        if decision.action == "merged":
            merge_mod.apply_merge(conn, seed, decision)
            conn.commit()
            stats.merged_into_existing += 1
            print(f"    并入已有事件 #{decision.event_id}（相似度 {decision.sim:.3f}）")
            return
    except Exception as e:  # 归并出错不应阻断建新事件
        print(f"    归并检查失败 {type(e).__name__}，按新事件处理")

    query = _query_for(seed)
    hits = search_hits(query, count=max_candidates, conn=conn,
                       note=f"seed={seed['raw_id']}")
    stats.searched += 1

    seen: list[tuple[set[str], int]] = [(_title_key(seed["title"]), simhash64(seed["title"]))]
    bucket: list[tuple[object, str, str]] = []  # (hit, body, relation)
    sites: set[str] = {seed["source"]}

    for hit in hits:
        if any(h in hit.url for h in BAD_HOSTS):
            continue
        if any(h in hit.url.lower() for h in BAD_SITES):
            continue
        if not hit.url.startswith("http"):
            continue
        url_norm = normalize_url(hit.url)
        if not url_norm or url_norm == seed["url_norm"]:
            continue
        if conn.execute("SELECT 1 FROM raw_item WHERE url_norm = ? LIMIT 1",
                        (url_norm,)).fetchone():
            continue

        stats.candidates += 1
        candidate_text = f"{hit.title}｜{hit.summary or hit.snippet}"[:600]
        try:
            rel = judge_relation(
                _seed_text(seed), candidate_text, ref_id=seed["raw_id"], conn=conn
            )
        except Exception as e:
            print(f"    判断失败 {hit.url[:50]}: {type(e).__name__}")
            continue
        if rel.relation == "unrelated":
            continue

        body = _fetch_body(hit.url, conn=conn)
        if len(body) < MIN_BODY:
            continue

        # 正文级终审：搜索摘要常常比正文更"贴题"，所以拿到正文要再问一次
        try:
            rel_body = judge_relation(
                _seed_text(seed), f"{hit.title}｜{body[:1500]}",
                ref_id=seed["raw_id"], conn=conn,
            )
        except Exception:
            continue
        if rel_body.relation == "unrelated":
            stats.body_rejected += 1
            continue
        if _is_near_dup(hit.title, body, seen):
            stats.duplicate += 1
            continue

        seen.append((_title_key(hit.title), simhash64(hit.title + body[:2000])))
        sites.add(hit.site_name or url_norm.split("/")[2])
        if rel_body.relation == "same_event":
            stats.same_event += 1
        else:
            stats.same_thread += 1
        bucket.append((hit, body[:MAX_STORE], rel_body.relation))

    if not bucket:
        return

    now = datetime.now(UTC).isoformat(timespec="seconds")
    event_id: int | None = None
    if any(rel == "same_event" for _, _, rel in bucket):
        cur = conn.execute(
            """INSERT INTO event (title, summary, importance, first_seen, last_updated, source_count)
               VALUES (?,?,?,?,?,?)""",
            (seed["topic"], seed["key_claim"], seed["importance"],
             timeutil.to_utc_iso(seed["published_at"]), now, len(sites)),
        )
        event_id = int(cur.lastrowid)
        conn.execute(
            "INSERT OR IGNORE INTO event_item (event_id, raw_id) VALUES (?,?)",
            (event_id, seed["raw_id"]),
        )
        conn.execute("UPDATE raw_item SET status='clustered' WHERE id=?", (seed["raw_id"],))

    for hit, body, relation in bucket:
        if _store(conn, hit, body, relation, now, event_id):
            if relation == "same_event":
                stats.inserted_event += 1
            else:
                stats.inserted_thread += 1

    if event_id is not None:
        conn.execute(
            "UPDATE event SET source_count = ?, last_updated = ? WHERE id = ?",
            (len(sites), now, event_id),
        )
        # 官方源专项：媒体稿容易堆满前 8 条，官方原文常常排不进来。
        # 分歧判定需要一手来源做基准，所以少了它要单独补一次。
        try:
            from . import official

            added = official.backfill_official(conn, event_id)
            if added:
                print(f"    官方源补入 {added} 条")
        except Exception as e:  # 补不到不影响事件本身
            print(f"    官方源补充失败：{type(e).__name__}")

    # 补向量与线索键：让新条目也能参与后续分析
    rows = conn.execute(
        "SELECT e.raw_id, r.title, e.topic, e.key_claim, e.entities, e.thread_key, e.embedding "
        "FROM extracted e JOIN raw_item r ON r.id=e.raw_id "
        "WHERE e.embedding IS NULL OR e.thread_key IS NULL"
    ).fetchall()
    pending_embed = [r for r in rows if r["embedding"] is None]
    for r in rows:
        if r["thread_key"] is None:
            conn.execute(
                "UPDATE extracted SET thread_key=? WHERE raw_id=?",
                (threads.thread_key_of(json.loads(r["entities"] or "[]"), r["topic"]), r["raw_id"]),
            )
    if pending_embed:
        texts = [f"{r['title']}。{r['topic']}。{r['key_claim']}"[:600] for r in pending_embed]
        mat = embed.embed_texts(texts)
        for r, vec in zip(pending_embed, mat, strict=True):
            conn.execute(
                "UPDATE extracted SET embedding=? WHERE raw_id=?",
                (embed.to_blob(vec), r["raw_id"]),
            )
    conn.commit()


def summarize_stats(stats: BackfillStats) -> str:
    cost_rows = ledger.summarize()
    total = sum(v["cost"] for v in cost_rows.values())
    return (
        f"种子 {stats.seeds} / 搜索 {stats.searched} / 候选 {stats.candidates}\n"
        f"  判定同事件 {stats.same_event} / 同线索 {stats.same_thread} / "
        f"正文终审拒 {stats.body_rejected} / 转载重复 {stats.duplicate}\n"
        f"  入库：进事件卡 {stats.inserted_event} 条，进线索 {stats.inserted_thread} 条；"
        f"并入已有事件 {stats.merged_into_existing} 个种子\n"
        f"  累计账本花费 ¥{total:.4f}"
    )
