"""DeepSeek 调用层。

三条约束贯穿始终：
  1) 只走 JSON Output，返回必须是可解析的对象，不做"从文本里抠 JSON"这种脏活。
  2) 每一次调用都过 ledger 记账 —— 成本数据不能靠事后补。
  3) 失败有界重试，且绝不在日志里打印密钥。

模型名注意：`deepseek-chat` / `deepseek-reasoner` 已于 2026-07-24 弃用，
现行是 `deepseek-flash`（默认）与 `deepseek-v4-pro`（贵 3 倍，只在需要推理时用）。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from openai import OpenAI

from . import config, ledger


@dataclass
class ChatResult:
    data: dict
    cost: float
    tokens_in: int
    tokens_out: int
    cache_hit_tokens: int
    latency_ms: int


_client: OpenAI | None = None


def client() -> OpenAI:
    global _client
    if _client is None:
        if not config.DEEPSEEK_API_KEY:
            raise RuntimeError(
                "缺少 DEEPSEEK_API_KEY。请在项目根创建 .env（参照 .env.example）。"
            )
        _client = OpenAI(
            api_key=config.DEEPSEEK_API_KEY,
            base_url=config.DEEPSEEK_BASE_URL,
            timeout=60.0,
            max_retries=2,
        )
    return _client


def _usage_of(resp) -> tuple[int, int, int]:
    u = getattr(resp, "usage", None)
    if u is None:
        return 0, 0, 0
    tin = int(getattr(u, "prompt_tokens", 0) or 0)
    tout = int(getattr(u, "completion_tokens", 0) or 0)
    # DeepSeek 专有字段：命中缓存的输入 token，用来算真实的省钱比例
    hit = int(getattr(u, "prompt_cache_hit_tokens", 0) or 0)
    return tin, tout, hit


def chat_json(
    *,
    stage: str,
    system: str,
    user: str,
    model: str | None = None,
    ref_id: int | None = None,
    max_tokens: int = 800,
    temperature: float = 0.2,
    thinking: bool = False,
    note: str = "",
    conn=None,
) -> ChatResult:
    """发起一次要求 JSON 输出的调用，并把这次调用记进账本。

    `thinking` 默认关闭：deepseek-flash 的思考模式**默认是开启的**，
    而开启后 ① 思维链 token 会计入 max_tokens，设小了就会返回空内容；
    ② temperature / top_p 等采样参数会被忽略。
    抽取属于机械任务，不需要推理，关掉既省钱又可控。
    """
    model = model or config.DEEPSEEK_MODEL
    started = time.perf_counter()

    kwargs: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
        "extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}},
    }
    if not thinking:
        # 思考模式下这两个参数不生效，传了也只会被忽略，索性别传
        kwargs["temperature"] = temperature

    resp = client().chat.completions.create(**kwargs)

    latency_ms = int((time.perf_counter() - started) * 1000)
    raw = (resp.choices[0].message.content or "").strip()
    tokens_in, tokens_out, hit = _usage_of(resp)

    if not raw:
        raise ValueError(
            f"模型返回空内容（thinking={thinking}, max_tokens={max_tokens}）。"
            "常见原因：思考模式吃掉了全部输出额度。"
        )

    cost = ledger.record(
        stage=stage,
        model=model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cache_hit_tokens=hit,
        ref_id=ref_id,
        prompt=user,
        response=raw,
        note=note,
        conn=conn,
    )

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"模型没有返回合法 JSON: {e}; 原文前 200 字: {raw[:200]}") from e

    return ChatResult(
        data=data,
        cost=cost,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cache_hit_tokens=hit,
        latency_ms=latency_ms,
    )
