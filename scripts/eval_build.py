"""生成人工标注表，用于评估四项指标。

设计上有两条讲究：

1. **标注表不带模型答案，也不带分组**。人一旦看到"这条被模型判成 X"或"这组是正样本"，
   判断会往那个方向靠。答案和分组存在 eval/*_key.json，评分时才读。

2. **M1 的负样本不是随机抽的**。真正能测出召回率的，是"看起来很像但不在一组"的对。
   所以 B 组取跨事件里相似度最高的那些——漏合并最可能发生在那里。

    python scripts/eval_build.py
生成：
    eval/m1.csv  eval/m1_key.json      事件对判定（60 对）
    eval/m2.csv  eval/m2_key.json      过滤判定（60 条）
    eval/m3.csv  eval/m3_key.json      摘要忠实度（20 张卡）
    eval/m4.csv  eval/m4_key.json      覆盖召回（你列 15 条当天事件）
"""

from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import numpy as np  # noqa: E402

from app import db, merge  # noqa: E402

OUT = BASE / "eval"
RNG = random.Random(20261209)   # 固定种子，保证换机器能复现同一批样本


def _items(conn) -> dict[int, dict]:
    rows = conn.execute(
        """SELECT ei.event_id, ei.raw_id, r.title, r.source, r.subtitle_hint,
                  x.key_claim, x.thread_key, x.relevance
           FROM event_item ei
           JOIN raw_item r ON r.id = ei.raw_id
           JOIN extracted x ON x.raw_id = ei.raw_id"""
    ).fetchall() if _has_col(conn, "raw_item", "subtitle_hint") else conn.execute(
        """SELECT ei.event_id, ei.raw_id, r.title, r.source,
                  x.key_claim, x.thread_key, x.relevance
           FROM event_item ei
           JOIN raw_item r ON r.id = ei.raw_id
           JOIN extracted x ON x.raw_id = ei.raw_id"""
    ).fetchall()

    out: dict[int, dict] = {}
    for r in rows:
        out[int(r["raw_id"])] = {
            "event_id": int(r["event_id"]),
            "raw_id": int(r["raw_id"]),
            "title": r["title"] or "",
            "source": r["source"] or "",
            "claim": r["key_claim"] or "",
            "thread": (r["thread_key"] or "").lower(),
        }
    return out


def _has_col(conn, table: str, col: str) -> bool:
    return any(r[1] == col for r in conn.execute(f"PRAGMA table_info({table})"))


def build_m1(conn, items: dict[int, dict]) -> tuple[list[dict], dict]:
    """60 对：A 组事件内 30 对，B 组跨事件高相似 20 对，C 组跨事件随机 10 对。"""
    by_event: dict[int, list[int]] = {}
    for rid, it in items.items():
        by_event.setdefault(it["event_id"], []).append(rid)

    pairs: list[dict] = []
    seen: set[tuple[int, int]] = set()

    def add(a: int, b: int, group: str) -> None:
        key = tuple(sorted((a, b)))
        if key in seen or a == b:
            return
        seen.add(key)
        pairs.append({"a": a, "b": b, "group": group})

    # A：事件内部比较，测"误合并"
    within: list[tuple[int, int]] = []
    for rids in by_event.values():
        for i in range(len(rids)):
            for j in range(i + 1, len(rids)):
                x, y = rids[i], rids[j]
                if items[x]["source"] != items[y]["source"]:   # 跨源更有意义
                    within.append((x, y))
    RNG.shuffle(within)
    for x, y in within[:30]:
        add(x, y, "A")

    # B：跨事件里最像的对，测"漏合并"
    ctx = merge.load_context(conn)
    cross: list[tuple[float, int, int]] = []
    eids = list(ctx.event_members)
    for i in range(len(eids)):
        for j in range(i + 1, len(eids)):
            va = ctx.event_members[eids[i]]
            vb = ctx.event_members[eids[j]]
            if not va or not vb:
                continue
            sim = float((ctx.unit[va] @ ctx.unit[vb].T).max())
            # 取最相似的那一对成员
            mat = ctx.unit[va] @ ctx.unit[vb].T
            idx = np.unravel_index(int(mat.argmax()), mat.shape)
            cross.append((sim, ctx.ids[va[int(idx[0])]], ctx.ids[vb[int(idx[1])]]))
    cross.sort(reverse=True)
    for _sim, x, y in cross[:20]:
        add(int(x), int(y), "B")

    # C：跨事件随机对，作为容易判的基线
    all_ids = list(items)
    others = [(a, b) for a in all_ids for b in all_ids
              if items[a]["event_id"] != items[b]["event_id"]]
    RNG.shuffle(others)
    for x, y in others:
        if len([p for p in pairs if p["group"] == "C"]) >= 10:
            break
        add(x, y, "C")

    RNG.shuffle(pairs)
    rows, key = [], {}
    for n, p in enumerate(pairs, 1):
        a, b = items[p["a"]], items[p["b"]]
        same = a["event_id"] == b["event_id"]
        rows.append({
            "编号": n,
            "报道A标题": a["title"][:80],
            "A来源": a["source"],
            "报道B标题": b["title"][:80],
            "B来源": b["source"],
            "判断（同事件/同线索/无关）": "",
        })
        key[str(n)] = {"group": p["group"], "model_same": same,
                       "raw_ids": [p["a"], p["b"]]}
    return rows, key


def build_m2(conn) -> tuple[list[dict], dict]:
    """60 条：被挡的 30 条 + 放行的 30 条，混合打乱。"""
    blocked = conn.execute(
        "SELECT raw_id, relevance FROM extracted WHERE relevance < 0.3 "
        "ORDER BY RANDOM() LIMIT 30"
    ).fetchall()
    allowed = conn.execute(
        "SELECT raw_id, relevance FROM extracted WHERE relevance >= 0.5 "
        "ORDER BY RANDOM() LIMIT 30"
    ).fetchall()

    rows, key = [], {}
    tag = [(r, "blocked") for r in blocked] + [(r, "allowed") for r in allowed]
    RNG.shuffle(tag)
    for n, (r, group) in enumerate(tag, 1):
        info = conn.execute(
            "SELECT r.title, r.source, x.topic, x.key_claim FROM raw_item r "
            "JOIN extracted x ON x.raw_id = r.id WHERE r.id = ?", (r["raw_id"],)
        ).fetchone()
        rows.append({
            "编号": n,
            "标题": (info["title"] or "")[:90],
            "来源": info["source"],
            "主题": (info["topic"] or "")[:40],
            "一句话事实": (info["key_claim"] or "")[:110],
            "判断（相关/无关）": "",
        })
        key[str(n)] = {"group": group, "relevance": float(r["relevance"])}
    return rows, key


def build_m3(conn, limit: int = 20) -> tuple[list[dict], dict]:
    """20 张卡：给摘要 + 某篇来源的原文摘录，判摘要是否忠实。"""
    cards = conn.execute(
        "SELECT id, title, summary FROM event WHERE summary IS NOT NULL "
        "ORDER BY RANDOM() LIMIT ?", (limit,)
    ).fetchall()
    rows, key = [], {}
    for n, c in enumerate(cards, 1):
        src = conn.execute(
            """SELECT r.source, r.content FROM event_item ei
               JOIN raw_item r ON r.id = ei.raw_id
               WHERE ei.event_id = ? AND r.content IS NOT NULL
               ORDER BY LENGTH(r.content) DESC LIMIT 1""", (c["id"],)
        ).fetchone()
        body = (src["content"] if src else "")[:900].replace("\n", " ")
        rows.append({
            "编号": n,
            "卡片标题": c["title"],
            "卡片摘要": c["summary"],
            "原文摘录": body,
            "原文来源": src["source"] if src else "",
            "判断（一致/有偏差/错误）": "",
        })
        key[str(n)] = {"event_id": int(c["id"]),
                       "source": src["source"] if src else ""}
    return rows, key


def build_m4() -> tuple[list[dict], dict]:
    rows = [{"序号": i, "当日事件（你填）": "", "库内最相似条目（自动填）": "",
             "是否命中（是/否）": ""} for i in range(1, 16)]
    return rows, {"note": "以某一天为窗口，人工列出当天公认的 AI 事件，再核对库里是否覆盖"}


def write_csv(path: Path, rows: list[dict]) -> None:
    # utf-8-sig：Excel 打开中文不乱码
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    db.init_db()
    with db.session() as conn:
        items = _items(conn)
        m1_rows, m1_key = build_m1(conn, items)
        m2_rows, m2_key = build_m2(conn)
        m3_rows, m3_key = build_m3(conn)
    m4_rows, m4_key = build_m4()

    for name, rows, key in (
        ("m1", m1_rows, m1_key), ("m2", m2_rows, m2_key),
        ("m3", m3_rows, m3_key), ("m4", m4_rows, m4_key),
    ):
        write_csv(OUT / f"{name}.csv", rows)
        (OUT / f"{name}_key.json").write_text(
            json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  {name}.csv  {len(rows)} 行")

    print("\n生成完毕。填完四个 csv 的最后一列后运行：python scripts/eval_score.py")


if __name__ == "__main__":
    main()
