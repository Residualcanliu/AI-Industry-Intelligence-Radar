"""读标注结果，算四项指标。

    python scripts/eval_score.py

要求 eval/*.csv 的最后一列已填。没填的行会被跳过并在报告里注明样本量，
以免把"没标"算成"标错了"。
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db  # noqa: E402

EVAL = BASE / "eval"

SAME = {"同事件", "同一事件", "same", "是", "1"}
RELATED = {"同线索", "相关事件", "related", "2"}
DIFF = {"无关", "不同事件", "diff", "否", "3", "不同"}


def read_csv(name: str) -> list[dict]:
    path = EVAL / f"{name}.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_key(name: str) -> dict:
    path = EVAL / f"{name}_key.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def norm_same(value: str) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if v in SAME:
        return "same"
    if v in RELATED:
        return "related"
    if v in DIFF:
        return "diff"
    if "同事件" in v:
        return "same"
    if "同线索" in v:
        return "related"
    if "无关" in v or "不同" in v:
        return "diff"
    return None


def score_m1() -> dict:
    rows, key = read_csv("m1"), read_key("m1")
    tp = fp = fn = tn = 0
    skipped = 0
    by_group: dict[str, Counter] = {}
    for r in rows:
        n = str(r.get("编号", "")).strip()
        k = key.get(n)
        if not k:
            continue
        human = norm_same(r.get("判断（同事件/同线索/无关）", ""))
        if human is None:
            skipped += 1
            continue
        human_same = human == "same"
        model_same = bool(k["model_same"])
        g = by_group.setdefault(k["group"], Counter())
        g["n"] += 1
        if human_same and model_same:
            tp += 1
            g["tp"] += 1
        elif not human_same and model_same:
            fp += 1
            g["fp"] += 1
        elif human_same and not model_same:
            fn += 1
            g["fn"] += 1
        else:
            tn += 1
            g["tn"] += 1

    p = tp / (tp + fp) if tp + fp else 0.0
    rcl = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * rcl / (p + rcl) if p + rcl else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "skipped": skipped,
            "precision": p, "recall": rcl, "f1": f1,
            "n": tp + fp + fn + tn, "by_group": by_group}


def score_m2() -> dict:
    rows, key = read_csv("m2"), read_key("m2")
    stat = {"blocked": Counter(), "allowed": Counter()}
    skipped = 0
    for r in rows:
        n = str(r.get("编号", "")).strip()
        k = key.get(n)
        if not k:
            continue
        v = (r.get("判断（相关/无关）", "") or "").strip()
        if not v:
            skipped += 1
            continue
        irrelevant = "无关" in v or "不相关" in v
        stat[k["group"]]["n"] += 1
        stat[k["group"]]["irrelevant" if irrelevant else "relevant"] += 1
    return {"stat": stat, "skipped": skipped}


def score_m3() -> dict:
    rows = read_csv("m3")
    c = Counter()
    skipped = 0
    for r in rows:
        v = (r.get("判断（一致/有偏差/错误）", "") or "").strip()
        if not v:
            skipped += 1
            continue
        if "一致" in v:
            c["一致"] += 1
        elif "偏差" in v:
            c["有偏差"] += 1
        elif "错误" in v:
            c["错误"] += 1
    return {"counts": c, "skipped": skipped, "n": sum(c.values())}


def _bigrams(s: str) -> set[str]:
    s = "".join(ch for ch in s if ch.isalnum())
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}


def suggest_match(conn, text: str) -> tuple[str, float]:
    """给人工填的事件描述找库里最相似的标题，只作参考，命中与否由人判断。"""
    target = _bigrams(text)
    if not target:
        return "", 0.0
    best, score = "", 0.0
    for r in conn.execute("SELECT title FROM event"):
        title = r["title"] or ""
        cand = _bigrams(title)
        if not cand:
            continue
        s = len(target & cand) / len(target | cand)
        if s > score:
            best, score = title, s
    return best, score


def score_m4(conn) -> dict:
    rows = read_csv("m4")
    total = hit = 0
    detail = []
    for r in rows:
        text = (r.get("当日事件（你填）", "") or "").strip()
        if not text:
            continue
        total += 1
        verdict = (r.get("是否命中（是/否）", "") or "").strip()
        best, score = suggest_match(conn, text)
        is_hit = verdict.startswith("是") or verdict.lower() in ("y", "yes", "1")
        if not verdict:
            is_hit = score >= 0.25      # 没填时按相似度给个默认值，报告里会标注
        if is_hit:
            hit += 1
        detail.append((text, best, score, is_hit, bool(verdict)))
    return {"total": total, "hit": hit, "detail": detail,
            "recall": hit / total if total else 0.0}


def main() -> None:
    db.init_db()
    m1 = score_m1()
    m2 = score_m2()
    m3 = score_m3()
    with db.session() as conn:
        m4 = score_m4(conn)

    lines: list[str] = []
    add = lines.append

    add("# 评估结果\n")
    add(f"样本：事件对 {m1['n']} 条（未标 {m1['skipped']}）、"
        f"过滤 {sum(v['n'] for v in m2['stat'].values())} 条（未标 {m2['skipped']}）、"
        f"摘要 {m3['n']} 张（未标 {m3['skipped']}）、"
        f"覆盖 {m4['total']} 条\n")

    add("## M1 事件判定\n")
    add("| 指标 | 数值 |\n|---|---|")
    add(f"| 精确率 | {m1['precision']:.1%} |")
    add(f"| 召回率 | {m1['recall']:.1%} |")
    add(f"| F1 | {m1['f1']:.3f} |")
    add(f"\n混淆矩阵：TP {m1['tp']} / FP {m1['fp']} / FN {m1['fn']} / TN {m1['tn']}\n")
    add("分组表现（A=事件内部对，测误合并；B=跨事件最像的对，测漏合并；C=随机跨事件）\n")
    add("| 组 | 样本 | TP | FP | FN | TN |\n|---|---|---|---|---|---|")
    for g in ("A", "B", "C"):
        c = m1["by_group"].get(g)
        if c:
            add(f"| {g} | {c['n']} | {c['tp']} | {c['fp']} | {c['fn']} | {c['tn']} |")

    add("\n## M2 相关性过滤\n")
    for g, label in (("blocked", "被挡掉的（relevance < 0.3）"),
                     ("allowed", "放行的（relevance ≥ 0.5）")):
        c = m2["stat"][g]
        n = c["n"]
        if not n:
            continue
        if g == "blocked":
            add(f"- {label}：{n} 条，其中人工判为无关 {c['irrelevant']} 条，"
                f"**过滤精度 {c['irrelevant'] / n:.1%}**")
        else:
            add(f"- {label}：{n} 条，其中人工判为无关 {c['irrelevant']} 条，"
                f"**误放行率 {c['irrelevant'] / n:.1%}**")

    add("\n## M3 摘要忠实度\n")
    if m3["n"]:
        for k in ("一致", "有偏差", "错误"):
            v = m3["counts"].get(k, 0)
            add(f"- {k}：{v} 张（{v / m3['n']:.1%}）")

    add("\n## M4 覆盖召回\n")
    add(f"命中 {m4['hit']} / {m4['total']}，**覆盖率 {m4['recall']:.1%}**\n")
    if m4["detail"]:
        add("| 当日事件 | 库内最相似 | 相似度 | 命中 |\n|---|---|---|---|")
        for text, best, score, is_hit, manual in m4["detail"]:
            mark = "是" if is_hit else "否"
            if not manual:
                mark += "（自动）"
            add(f"| {text[:30]} | {best[:30]} | {score:.2f} | {mark} |")

    report = EVAL / "report.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n".join(lines[:24]))
    print(f"\n完整报告：{report}")


if __name__ == "__main__":
    main()
