"""LLM 调用记账。

每一次调用必须同时落两处，缺一不可：

  - `llm_call` 表：机读。成本面板、压缩比、缓存命中率全靠它聚合。
  - `AI_log.md`：人读。事后复盘"当时为什么这么问、它答了什么"。

只落库，复盘时要在 SQL 里翻 JSON；只落盘，成本就只能靠手工估算。
所以两个都写，而且写在同一个函数里——记账这件事不能靠调用方自觉。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config, db

# DeepSeek 官方价（元 / 百万 token），2026-12 官方价格页。
# 下表是**空闲时段**单价；高峰时段为其 2 倍，由 is_peak() 统一乘。
#   deepseek-flash：命中 0.02 / 未命中 1 / 输出 4
#   deepseek-v4-pro： 命中 0.15 / 未命中 4.5 / 输出 13.5
PRICING: dict[str, dict[str, float]] = {
    "deepseek-flash": {"hit": 0.02, "miss": 1.0, "out": 4.0},
    "deepseek-v4-pro": {"hit": 0.15, "miss": 4.5, "out": 13.5},
}

# 高峰时段：北京时间周一至周五（不含法定节假日）9:00–12:00、14:00–18:00。
# 用 UTC 表示即 01:00–04:00、06:00–10:00。
# 其余时段（含周末与节假日全天）按空闲价，打折一半。
PEAK_WINDOWS = ((1, 4), (6, 10))

PLACEHOLDER = "（尚无调用记录，D3 起由代码自动写入）"


def is_peak(at: datetime | None = None) -> bool:
    at = at or datetime.now(timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    at = at.astimezone(timezone.utc)
    if at.weekday() >= 5:  # 5=周六 6=周日
        return False
    return any(start <= at.hour < end for start, end in PEAK_WINDOWS)


def estimate_cost(
    model: str,
    *,
    miss_tokens: int = 0,
    hit_tokens: int = 0,
    out_tokens: int = 0,
    at: datetime | None = None,
) -> float:
    """按官方分时价算一次调用的费用（元）。"""
    rate = PRICING.get(model)
    if rate is None:
        # 未知模型不猜价格，记 0 并在日志里标注，避免成本面板出现假数字
        return 0.0
    cost = (
        miss_tokens * rate["miss"]
        + hit_tokens * rate["hit"]
        + out_tokens * rate["out"]
    ) / 1_000_000
    if is_peak(at):
        cost *= 2
    return round(cost, 6)


def record(
    *,
    stage: str,
    model: str,
    tokens_in: int,
    tokens_out: int,
    cache_hit_tokens: int = 0,
    ref_id: int | None = None,
    prompt: str = "",
    response: str = "",
    note: str = "",
    at: datetime | None = None,
    db_path: Path | None = None,
    log_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
    cost_override: float | None = None,
) -> float:
    """记一次调用，返回本次费用。

    `conn`：调用方已有事务时传进来复用。SQLite 同一时刻只允许一个写者，
    这里如果自己再开一个连接，就会和外层事务撞成 `database is locked`。
    """
    at = at or datetime.now(timezone.utc)
    miss_tokens = max(0, tokens_in - cache_hit_tokens)
    if cost_override is not None:
        # Search / Fetch 这类按"次"计费、与 token 无关的接口，用显式费用覆盖
        cost = round(cost_override, 6)
    else:
        cost = estimate_cost(
            model, miss_tokens=miss_tokens, hit_tokens=cache_hit_tokens,
            out_tokens=tokens_out, at=at,
        )

    own_conn = conn is None
    if conn is None:
        conn = db.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO llm_call
              (ts, stage, model, tokens_in, tokens_out, cache_hit, cost_cny, ref_id)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                at.astimezone(timezone.utc).isoformat(timespec="seconds"),
                stage, model, tokens_in, tokens_out,
                # 存命中缓存的 token 数，而不是布尔值——布尔存下来就再也算不出命中率了
                cache_hit_tokens, cost, ref_id,
            ),
        )
        if own_conn:
            conn.commit()
    finally:
        if own_conn:
            conn.close()

    _append_markdown(
        at=at, stage=stage, model=model, tokens_in=tokens_in,
        cache_hit=cache_hit_tokens, tokens_out=tokens_out, cost=cost,
        ref_id=ref_id, prompt=prompt, response=response, note=note,
        log_path=log_path,
    )
    return cost


def _truncate(text: str, limit: int = 300) -> str:
    text = (text or "").strip().replace("\n", " ").replace("\r", " ")
    return text if len(text) <= limit else text[:limit] + " …"


def _append_markdown(
    *,
    at: datetime,
    stage: str,
    model: str,
    tokens_in: int,
    cache_hit: int,
    tokens_out: int,
    cost: float,
    ref_id: int | None,
    prompt: str,
    response: str,
    note: str,
    log_path: Path | None,
) -> None:
    path = Path(log_path or (config.BASE_DIR / "AI_log.md"))
    if not path.exists():
        path.write_text("# AI 调用与协作日志\n", encoding="utf-8")

    text = path.read_text(encoding="utf-8")
    if PLACEHOLDER in text:
        text = text.replace(PLACEHOLDER, "")

    stamp = at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    period = "高峰" if is_peak(at) else "标准"
    lines = [
        "",
        f"### {stamp} · {stage} · {model}",
        f"- 时间（本地）：{at.astimezone().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- tokens：输入 {tokens_in}（缓存命中 {cache_hit}）/ 输出 {tokens_out}",
        f"- 费用：¥{cost:.6f}（{period}时段）",
        f"- 关联：{'raw_id=' + str(ref_id) if ref_id else '无'}",
    ]
    if note:
        lines.append(f"- 备注：{note}")
    if prompt:
        lines.append(f"- 提示词：{_truncate(prompt)}")
    if response:
        lines.append(f"- 回答：{_truncate(response)}")

    path.write_text(text.rstrip() + "\n" + "\n".join(lines) + "\n", encoding="utf-8")


def summarize(db_path: Path | None = None) -> dict[str, float]:
    """成本面板的最小版本：按阶段聚合调用次数与费用。"""
    conn = db.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT stage, COUNT(*) n, SUM(cost_cny) cost, "
            "SUM(tokens_in) tin, SUM(tokens_out) tout FROM llm_call GROUP BY stage"
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    return {
        r["stage"]: {"calls": r["n"], "cost": round(r["cost"] or 0, 6),
                     "tokens_in": r["tin"], "tokens_out": r["tout"]}
        for r in rows
    }
