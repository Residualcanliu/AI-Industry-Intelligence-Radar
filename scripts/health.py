"""数据链路体检：逐段验证，不靠"看起来没问题"。

设计原则：
    每一段都定义一个**可以从库里查出来的数字**，并给出期望值。
    不做"感觉还行"的判断——链路失效的表现往往是"没报错但数据不对"，
    这轮已经吃过两次亏（无向量、同批重复）。

    python scripts/health.py
    python scripts/health.py --verbose   # 附加明细
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import db, merge, official  # noqa: E402

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


@dataclass
class Check:
    stage: str
    name: str
    value: str
    expect: str
    status: str
    hint: str = ""


def _dt_now():
    return datetime.now(UTC)


def _dt_of(value: str | None):
    """解析库里的时间。格式混用带/不带时区，统一按 UTC 处理。"""
    if not value:
        return datetime(1970, 1, 1, tzinfo=UTC)
    s = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=UTC)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _fmt(n) -> str:
    return f"{n:,}" if isinstance(n, int) else str(n)


def run_checks(conn: sqlite3.Connection, verbose: bool = False) -> list[Check]:
    out: list[Check] = []
    now = datetime.now(UTC)

    # ---- S1 采集 ----
    srcs = conn.execute(
        "SELECT source, COUNT(*) n, MAX(fetched_at) last FROM raw_item GROUP BY source"
    ).fetchall()
    real = [s for s in srcs if s["source"] not in ("backfill", "history")]
    out.append(Check("S1 采集", "有数据的源", f"{len(real)} 个", ">= 8",
                     PASS if len(real) >= 8 else WARN,
                     "、".join(s["source"] for s in real)))

    # 单个源静默失效是最难发现的问题：总数还在涨（别的源在干活），
    # 但某个源已经几天没进新条目。掘金在机房能否拿到 feed，就属于这类。
    stale = []
    for s in real:
        if not s["last"]:
            continue
        age_d = (_dt_now() - _dt_of(s["last"])).days
        if age_d >= 7:
            stale.append(f"{s['source']}({age_d}天)")
    out.append(Check("S1 采集", "7 天无新增的源", ", ".join(stale) or "无", "尽量为空",
                     PASS if not stale else WARN,
                     "可能是源失效，也可能是该站更新慢"))

    newest = max((s["last"] or "" for s in srcs), default="")
    if newest:
        try:
            age_h = (now - datetime.fromisoformat(newest.replace("Z", "+00:00"))).total_seconds() / 3600
            out.append(Check("S1 采集", "最近一次采集距今", f"{age_h:.1f} 小时", "< 24",
                             PASS if age_h < 24 else WARN))
        except ValueError:
            pass

    # ---- S2 去重 ----
    # 同一 URL 被多个社区推荐（HN + Lobsters）时，两条都会入库并标 status='dup'，
    # 这是刻意的：它记录"热度"，但不算"来源数"（指向的仍是同一篇文章）。
    # 所以要检查的不是"有没有重复 URL"，而是"每组里主条目是否恰好一条"。
    groups = conn.execute(
        "SELECT url_norm, COUNT(*) n, SUM(status = 'dup') d FROM raw_item "
        "GROUP BY url_norm HAVING COUNT(*) > 1"
    ).fetchall()
    bad_groups = [g for g in groups if g["n"] - (g["d"] or 0) != 1]
    out.append(Check("S2 去重", "跨源重复标记", f"{len(groups)} 组 / 异常 {len(bad_groups)}",
                     "每组 1 主条目",
                     PASS if not bad_groups else FAIL,
                     "同一 URL 被多社区推荐时保留 1 主 + N dup"))

    total = conn.execute("SELECT COUNT(*) c FROM raw_item").fetchone()["c"]
    uniq_sha = conn.execute("SELECT COUNT(DISTINCT simhash) c FROM raw_item").fetchone()["c"]
    out.append(Check("S2 去重", "SimHash 去重后留存率",
                     f"{uniq_sha / total:.1%}" if total else "-", "> 50%",
                     PASS if total and uniq_sha / total > 0.5 else WARN))

    # ---- S3 抽取 ----
    st = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) n FROM raw_item GROUP BY status")}
    pending = st.get("new", 0)
    out.append(Check("S3 抽取", "待抽取积压", f"{pending}", "= 0",
                     PASS if pending == 0 else WARN, "status='new'"))

    ext_n = conn.execute("SELECT COUNT(*) c FROM extracted").fetchone()["c"]
    out.append(Check("S3 抽取", "已抽取条目", f"{ext_n:,}", "= 库存条目数",
                     PASS if ext_n >= total * 0.95 else WARN))

    noise = conn.execute("SELECT COUNT(*) c FROM extracted WHERE relevance < 0.3").fetchone()["c"]
    out.append(Check("S3 抽取", "低相关度占比", f"{noise / ext_n:.0%}" if ext_n else "-",
                     "< 45%", PASS if ext_n and noise / ext_n < 0.45 else WARN))

    # ---- S4 向量 ----
    no_vec = conn.execute(
        "SELECT COUNT(*) c FROM extracted WHERE embedding IS NULL").fetchone()["c"]
    out.append(Check("S4 向量", "缺向量条目", f"{no_vec}", "= 0",
                     PASS if no_vec == 0 else FAIL, "缺向量会让归并静默判新建"))

    lens = conn.execute(
        "SELECT DISTINCT LENGTH(embedding) l FROM extracted WHERE embedding IS NOT NULL").fetchall()
    dims = sorted({r["l"] for r in lens if r["l"]})
    out.append(Check("S4 向量", "向量维度一致", f"{len(dims)} 种长度", "= 1 种",
                     PASS if len(dims) == 1 else FAIL,
                     f"字节数 {dims}" if dims else ""))

    # ---- S5 归并 ----
    ctx = merge.load_context(conn)
    ids = list(ctx.event_members)
    dup_pairs = 0
    worst = 0.0
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ctx.event_members[ids[i]], ctx.event_members[ids[j]]
            if not a or not b:
                continue
            sim = float((ctx.unit[a] @ ctx.unit[b].T).max())
            worst = max(worst, sim)
            if sim >= 0.82:
                dup_pairs += 1
    out.append(Check("S5 归并", "疑似重复事件对", f"{dup_pairs} 组", "= 0",
                     PASS if dup_pairs == 0 else FAIL,
                     f"最高相似度 {worst:.3f}；有重复就跑 dedupe_events.py"))

    ev_n = len(ids)
    out.append(Check("S5 归并", "事件数", f"{ev_n}", ">= 1",
                     PASS if ev_n >= 1 else WARN))

    # ---- S6 补源 ----
    thin = conn.execute(
        "SELECT COUNT(*) c FROM event WHERE source_count <= 1").fetchone()["c"]
    avg_src = conn.execute("SELECT AVG(source_count) a FROM event").fetchone()["a"] or 0
    out.append(Check("S6 补源", "平均来源数", f"{avg_src:.1f}", ">= 3",
                     PASS if avg_src >= 3 else WARN,
                     f"单源事件 {thin} 个"))
    out.append(Check("S6 补源", "单源事件", f"{thin} 个", "= 0",
                     PASS if thin == 0 else WARN, "补源失败的信号"))

    # ---- S7 官方源 ----
    off = sum(1 for e in conn.execute("SELECT id FROM event") if official.has_official(conn, e["id"]))
    out.append(Check("S7 官方源", "有官方源的事件", f"{off} / {ev_n}", ">= 50%",
                     PASS if ev_n and off / ev_n >= 0.5 else WARN,
                     "官方缺席时分歧只能靠二手交叉比对"))

    # ---- S8 成卡 ----
    # 单看 importance 不够：每张卡独立打分，看不到全局，全落一档是常态。
    # 真正要保证的是"前端有可用的排序键"，所以看 (重要度, 来源数) 的组合是否分散。
    combos = conn.execute(
        "SELECT COUNT(*) c FROM (SELECT importance, source_count FROM event "
        "GROUP BY importance, source_count)").fetchone()["c"]
    dist = conn.execute(
        "SELECT COUNT(DISTINCT importance) c FROM event").fetchone()["c"]
    out.append(Check("S8 成卡", "排序区分度",
                     f"{combos} 种组合 / 重要度 {dist} 档", ">= 3 种组合",
                     PASS if combos >= 3 else WARN,
                     "重要度趋同时靠来源数与 heat 区分"))

    no_card = conn.execute("SELECT COUNT(*) c FROM event WHERE timeline IS NULL").fetchone()["c"]
    dirty = conn.execute("SELECT COUNT(*) c FROM event WHERE dirty=1").fetchone()["c"]
    out.append(Check("S8 成卡", "缺卡事件", f"{no_card}", "= 0",
                     PASS if no_card == 0 else FAIL, "timeline 为空即没做过卡"))
    out.append(Check("S8 成卡", "待重建卡片", f"{dirty}", "= 0",
                     PASS if dirty == 0 else WARN, "dirty=1"))

    # 时间线必须倒序
    bad_order = 0
    for r in conn.execute("SELECT id, timeline FROM event WHERE timeline IS NOT NULL"):
        try:
            ts = [str(n.get("ts") or "") for n in json.loads(r["timeline"])]
        except json.JSONDecodeError:
            continue
        if ts != sorted(ts, reverse=True):
            bad_order += 1
    out.append(Check("S8 成卡", "时间线顺序错误", f"{bad_order} 个", "= 0",
                     PASS if bad_order == 0 else WARN, "应为最近在前"))

    # 引文完整性
    tot_sides = blank = 0
    for r in conn.execute("SELECT disagreements FROM event WHERE disagreements IS NOT NULL"):
        try:
            for g in json.loads(r["disagreements"]):
                for s in g.get("sides", []):
                    tot_sides += 1
                    if not (s.get("quote") or "").strip():
                        blank += 1
        except json.JSONDecodeError:
            continue
    ratio = blank / tot_sides if tot_sides else 0
    out.append(Check("S8 成卡", "分歧引文覆盖", f"{1 - ratio:.0%}（共 {tot_sides} 侧）", "> 50%",
                     PASS if tot_sides and ratio < 0.5 else WARN,
                     f"未说明 {blank} 侧，属正常形态"))

    # 卡片新鲜度：抓"跑批成功但没产出"这种空转。
    # 结构完整性全绿、但连续几天没有新事件卡，说明采集到了却聚不成事件
    # ——这一轮就发生了：15 个种子全是论文，117 个候选 0 条同事件。
    latest = conn.execute("SELECT MAX(last_updated) FROM event").fetchone()[0]
    age_h = (_dt_now() - _dt_of(latest)).total_seconds() / 3600 if latest else 1e9
    out.append(Check("S8 成卡", "最近一次成卡距今", f"{age_h:.0f} 小时", "< 72",
                     PASS if age_h < 72 else WARN,
                     "长期不变=采集有了但没聚成事件"))

    # ---- S9 输出 ----
    # 校验跑批实际写出的那份；docs/ 下是人工确认过的发布快照，不参与体检
    sample = BASE / "data" / "sample_events.json"
    if sample.exists():
        try:
            cards_in_file = len(json.loads(sample.read_text(encoding="utf-8")))
            out.append(Check("S9 输出", "导出与库一致", f"{cards_in_file} / {ev_n}", "= 事件数",
                             PASS if cards_in_file == ev_n else WARN,
                             "不一致就重跑 build_cards --export"))
        except (json.JSONDecodeError, OSError):
            out.append(Check("S9 输出", "导出文件可读", "失败", "可解析", FAIL))
    else:
        out.append(Check("S9 输出", "导出文件存在", "缺失", "存在", WARN))

    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    db.init_db()
    with db.session() as conn:
        checks = run_checks(conn, args.verbose)

    print(f"{'阶段':<10}{'检查项':<18}{'实际值':<20}{'期望':<12}{'结论':<7}备注")
    print("-" * 96)
    for c in checks:
        print(f"{c.stage:<10}{c.name:<18}{c.value:<20}{c.expect:<12}{c.status:<7}{c.hint[:30]}")

    print("-" * 96)
    n = {s: sum(1 for c in checks if c.status == s) for s in (PASS, WARN, FAIL)}
    print(f"PASS {n[PASS]} · WARN {n[WARN]} · FAIL {n[FAIL]}")
    if n[FAIL]:
        print("\n需要处理：")
        for c in checks:
            if c.status == FAIL:
                print(f"  [{c.stage}] {c.name}：{c.value}（期望 {c.expect}）— {c.hint}")
        # 非零退出：定时任务据此判断"这一轮跑坏了"，而不是只看进程有没有崩
        sys.exit(1)


if __name__ == "__main__":
    main()
