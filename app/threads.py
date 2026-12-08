"""线索（thread）归并。

产品分两层：Event（一次性事件）与 Thread（持续演进的线索）。
Thread 的实现刻意做得很轻——不新建聚类，只用主体名做键：
同一主体的事件按时间排起来，就是一条线索的时间线。

这样做的代价是键会不完美：「DeepMind」与「Google DeepMind」会被当成两条线索。
接受这个代价，因为轻量方案能覆盖 80% 的场景，而真正的实体消解值得单独做一期。
"""

from __future__ import annotations

import re

# 归一化时去掉的通用后缀，避免"某某科技有限公司"与"某某"分成两条线索
_SUFFIXES = (
    "股份有限公司", "有限公司", "公司", "集团", "科技", "研究院", "实验室",
    " inc.", " inc", " ltd.", " ltd", " corp.", " corp", " co.", " llc",
)

# 不是主体的词。实测不加这张表会产出 "llm"（7 条）、"hacker news"（4 条）这类假线索。
_GENERIC = {
    "ai", "a.i.", "llm", "llms", "agent", "agents", "agentic", "agi",
    "大模型", "人工智能", "机器学习", "深度学习", "智能体", "模型", "算法",
    "hacker news", "show hn", "github", "arxiv", "hugging face", "pypi",
    "新闻", "资讯", "科技", "开源", "论文", "研究", "工具", "框架",
    "openai api", "api", "sdk", "gpu", "tpu", "transformer",
}


def normalize_entity(name: str) -> str:
    s = (name or "").strip().lower()
    s = re.sub(r"[《》「」【】\"'“”‘’()（）\[\]]", "", s)
    s = re.sub(r"\s+", " ", s)
    for suf in _SUFFIXES:
        if s.endswith(suf):
            s = s[: -len(suf)].strip()
    return s


def thread_key_of(entities: list[str], topic: str = "") -> str | None:
    """从实体列表里取"主体"作为线索键。

    跳过泛指词（llm / 大模型 / hacker news 之类），取第一个具体的实体。
    抽取 prompt 要求模型把最重要的实体放前面，实测多数情况成立；
    全部是泛指词时返回 None——宁可不归并，也不要拿主题字符串硬凑。
    """
    for e in entities or []:
        key = normalize_entity(str(e))
        if len(key) >= 2 and key not in _GENERIC:
            return key[:40]
    return None


# 中英文同一主体的别名。不做它就会出现"查 google 查不到谷歌的报道"。
# 只收确定等价的，宁可少收：错误合并比漏合并更难发现。
_ALIAS: dict[str, str] = {
    "谷歌": "google",
    "google": "google",
    "谷歌 deepmind": "google",
    "google deepmind": "google",
    "deepmind": "google",
    "微软": "microsoft",
    "microsoft": "microsoft",
    "微软研究院": "microsoft",
    "msra": "microsoft",
    "苹果": "apple",
    "apple": "apple",
    "字节跳动": "bytedance",
    "bytedance": "bytedance",
    "阿里": "alibaba",
    "阿里巴巴": "alibaba",
    "alibaba": "alibaba",
    "腾讯": "tencent",
    "tencent": "tencent",
    "百度": "baidu",
    "baidu": "baidu",
    "英伟达": "nvidia",
    "nvidia": "nvidia",
}


def alias_group(key: str) -> list[str]:
    """返回同一主体的所有写法。查线索时要一起查，否则会漏掉另一半。

    例：alias_group("google") -> ["谷歌", "google", "google deepmind", "deepmind"]
    未知主体原样返回，不影响调用方。
    """
    k = (key or "").strip().lower()
    if not k:
        return []
    canonical = _ALIAS.get(k)
    if canonical is None:
        return [k]
    return [k2 for k2, v in _ALIAS.items() if v == canonical]
