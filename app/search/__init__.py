"""搜索层入口：按名字取 provider，缺省按可用密钥自动选。

选择策略（结合免费额度与语言覆盖）：
    · 日常补源      优先 baidu（中文强、每天 50 次免费，够 15–30 次/天的用量）
    · 批量回填      用 tavily（每月 1000 次，适合一次跑一两百次）
    · deepseek      留作兜底，质量稳定但按次计费
"""

from __future__ import annotations

import os

# 必须导入 config：它负责 load_dotenv()。
# 少了这一行，单独跑本模块时 os.getenv 全是空，会误报"没有可用搜索服务"。
from .. import config  # noqa: F401
from .baidu import BaiduProvider
from .base import Hit, SearchProvider, to_iso
from .deepseek import DeepseekProvider
from .tavily import TavilyProvider

__all__ = ["Hit", "SearchProvider", "to_iso", "get_provider", "available"]

_REGISTRY = {
    "baidu": BaiduProvider,
    "tavily": TavilyProvider,
    "deepseek": DeepseekProvider,
}


def available() -> list[str]:
    """返回当前环境里配了密钥、可以直接用的 provider。"""
    out = []
    if os.getenv("BAIDU_API_KEY"):
        out.append("baidu")
    if os.getenv("TAVILY_API_KEY"):
        out.append("tavily")
    if os.getenv("DEEPSEEK_API_KEY"):
        out.append("deepseek")
    return out


def get_provider(name: str | None = None) -> SearchProvider:
    """取一个 provider。name 为空时按 baidu → tavily → deepseek 的顺序选第一个可用的。"""
    if name:
        cls = _REGISTRY.get(name)
        if cls is None:
            raise ValueError(f"未知的搜索服务：{name}（可选 {', '.join(_REGISTRY)}）")
        return cls()
    for candidate in ("baidu", "tavily", "deepseek"):
        if candidate in available():
            return _REGISTRY[candidate]()
    raise RuntimeError("没有可用的搜索服务，请在 .env 里配置 BAIDU_API_KEY 或 TAVILY_API_KEY")
