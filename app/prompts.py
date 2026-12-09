"""抽取结果的形状定义与提示词。

提示词单独成文件的原因：它会反复改，而且每次改都会影响评测分数。
把它和业务代码分开，才能做到"改 prompt 不动逻辑"，也才能对着 git 历史
解释"为什么这一版比上一版准了 6 个点"。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, field_validator

EVENT_TYPES = (
    "模型发布", "产品上线", "融资并购", "研究论文",
    "政策监管", "人事变动", "观点评论", "其他",
)

EventType = Literal[
    "模型发布", "产品上线", "融资并购", "研究论文",
    "政策监管", "人事变动", "观点评论", "其他",
]


class ExtractResult(BaseModel):
    topic: str
    entities: list[str] = []
    key_claim: str
    event_type: EventType = "其他"
    importance: int = 3
    relevance: float = 0.5

    @field_validator("event_type", mode="before")
    @classmethod
    def coerce_type(cls, v):
        # 模型偶尔会自创类别。与其丢掉整次调用，不如归到"其他"
        return v if v in EVENT_TYPES else "其他"

    @field_validator("importance", mode="before")
    @classmethod
    def clamp_importance(cls, v):
        try:
            return max(1, min(5, int(v)))
        except (TypeError, ValueError):
            return 3

    @field_validator("relevance", mode="before")
    @classmethod
    def clamp_relevance(cls, v):
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return 0.5

    @field_validator("topic", "key_claim")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("字段为空")
        return v

    @field_validator("entities", mode="before")
    @classmethod
    def to_str_list(cls, v):
        if not isinstance(v, list):
            return []
        return [str(x).strip() for x in v if str(x).strip()][:5]


SYSTEM_EXTRACT = """你是 AI 行业情报分析员。给定一条资讯的标题与正文，抽取结构化信息。

只输出一个 JSON 对象，不要输出解释、不要用 markdown 代码块、不要输出多余字段。
字段定义：
- topic：6-14 个字，概括这条资讯的"事件主题"。不要照抄标题，要提炼成"谁对什么做了什么"。
- entities：数组，最多 5 个，只放组织 / 产品 / 模型 / 人物这类实体名，不要放形容词。
- key_claim：一句话陈述核心事实，不超过 60 字，必须能在原文中找到依据。不要推测。
- event_type：只能从 ["模型发布","产品上线","融资并购","研究论文","政策监管","人事变动","观点评论","其他"] 里选一个。
- importance：1-5 的整数。**读者是 AI 工程师**，按"对他有没有用"打：
  5 = 新范式或旗舰级：头部公司发布新一代模型/框架，有可验证的指标或代码，且会被广泛引用；
  4 = 明确的发布或能力更新：有具体数字、有仓库或 API，属同代内的推进；
  3 = 增量进展：版本升级、小幅能力提升、只有单一来源的更新；
  2 = 观点、解读、二手汇总，没有新事实；
  1 = 边缘信息。
  **要敢于用低档**：一件事如果只是"某家媒体又报道了一次"，就是 2 分，
  不要因为文笔长、来源多就往 4 靠。全表都打同一档等于没有排序。
- relevance：0-1 的浮点数，表示与"AI 行业动态"的相关度。纯产品广告、纯招聘、纯教程应低于 0.3。

判断原则：
- 只根据给定文本判断，不要引入文本之外的知识。
- 文本信息不足时，降低 relevance 与 importance，不要编造细节。
- 如果只有标题没有正文，key_claim 必须写成"标题所陈述的内容"，且 relevance 不超过 0.6。
"""


JUDGE_RELATION_SYSTEM = """你是资讯归类员。给定两条报道，判断它们的关系，只能从三档里选一档。

三档定义：

1. same_event —— 同一事件。同一主体、同一动作、同一批次。
   官方博客与媒体转述、翻译、转载、同一份声明的不同媒体版本，都算同一事件。

2. same_thread —— 同一条线索，但不是同一事件。同一主体在持续演进。
   例如：比特币价格从 5 万跌到 4.1 万，被分两次报道；某公司先后两次发布不同版本的模型；
   同一政策从提出到落地，被多次报道。它们属于同一条线索上的不同事件。

3. unrelated —— 不相关。
   包括：同一领域的不同主体各自做事（两家不同公司分别开源固件）；
   只是主题相近或同属一个大趋势（银行收紧 AI 使用 vs NSA 考虑限制，是同一趋势下的两个主体）；
   明显无关。

关键区分，按顺序问：
- 主体是同一个吗？不是 → unrelated
- 是同一个动作、同一批次吗？是 → same_event
- 是同一主体的另一次动作或后续进展吗？是 → same_thread
- 其余 → unrelated

注意：不要因为"都在讲同一件事"就给 same_event，要看是不是同一批次。
不要因为"措辞完全不同"就给 unrelated，要看主体与动作是否一致。

只输出 JSON：{"relation": "same_event|same_thread|unrelated", "reason": "不超过 30 字", "confidence": 0.0-1.0}"""


class RelationResult(BaseModel):
    relation: Literal["same_event", "same_thread", "unrelated"] = "unrelated"
    reason: str = ""
    confidence: float = 0.5

    @field_validator("relation", mode="before")
    @classmethod
    def coerce_relation(cls, v):
        v = str(v or "").strip()
        return v if v in ("same_event", "same_thread", "unrelated") else "unrelated"

    @field_validator("confidence", mode="before")
    @classmethod
    def clamp_conf(cls, v):
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return 0.5


# ---------------------------------------------------------------- 事件卡


class TimelineNode(BaseModel):
    ts: str = ""
    text: str = ""
    source: str = ""
    url: str = ""


class DisagreementSide(BaseModel):
    source: str = ""
    quote: str = ""
    url: str = ""


class Disagreement(BaseModel):
    claim: str = ""
    sides: list[DisagreementSide] = []
    note: str = ""


class EventCard(BaseModel):
    """事件卡 = 一个事件的可读档案。

    它同时是三种东西的载体：网页详情页、MCP 工具返回值、长期沉淀的记录。
    所以每个字段都要能被单独取用，而不是塞进一大段散文。
    """

    title: str
    summary: str
    why_it_matters: str
    importance: int = 3
    timeline: list[TimelineNode] = []
    disagreements: list[Disagreement] = []

    @field_validator("importance", mode="before")
    @classmethod
    def clamp_imp(cls, v):
        try:
            return max(1, min(5, int(v)))
        except (TypeError, ValueError):
            return 3

    @field_validator("title", "summary")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("字段为空")
        return v


EVENT_CARD_SYSTEM = """你是 AI 行业情报编辑。给定同一事件的多家报道，写出一张事件卡。

**读者是 AI 工程师**：他关心"这东西能不能用、怎么接入、数字口径可不可信"，
不关心市场情绪与战略解读。所以判断要落到工程层面。

只输出一个 JSON 对象，不要解释、不要用 markdown 代码块。

字段要求：
- title：事件名，不超过 28 字。格式是"谁 + 做了什么"，不要照抄任何一篇的标题。
- summary：一句话事实，60-90 字。只陈述事实，不评价，必须能在给定文本中找到依据。
  涉及数字时写清口径（是基准测试还是现场演示、样本量多大）。
- why_it_matters：1-2 句，从工程角度说明价值。优先写：能力边界在哪、有没有开源或 API、
  与上一代比变了什么。避免"标志着""引领"这类空话。
- importance：1-5 整数。5 = 行业级影响，3 = 值得关注，1 = 边缘。
- timeline：事件演进节点，2-6 条，**按时间倒序（最近的排最前）**。每条 {"ts": 时间, "text": 该时点发生了什么, "source": 来源名, "url": 原文链接}。
  只写真正的进展（发布、回应、数据公开、质疑），不要写"某媒体又报道了一次"。
  读者最关心最新的进展，所以最新一条必须在最上面。
- disagreements：来源之间说法不一致的地方，0-4 条。每条
  {"claim": 争议点是什么, "sides": [{"source": 来源名, "quote": 原文原句, "url": 链接}], "note": 一句话说明差异性质}
  quote 必须**逐字摘自**给定文本，不要改写、不要翻译、不要拼接。
  引用必须是**直接谈到这个争议点**的原句；只是同主题、泛泛相关的句子不算。
  **重要**：如果某一方的立场是"没有明确说明"，该 side 的 quote 留空字符串，
  只填 source，不要为了凑引文去引用一句无关的话。分歧的一种常见形态就是"说了 vs 没说"。
  判断标准：如果 note 里写得出"两家表述基本一致，只是措辞不同"，那这就**不是**分歧，
  直接删掉这一条，不要输出。只保留"事实层面确实对不上"或"一方说了另一方没说"的条目。
  如果各家说法一致，disagreements 返回空数组。

原则：
- 不要引入给定文本之外的知识。不确定的数字宁可不写。
- 分歧只在"同一事实的不同说法"时记录。单纯的详略差异不算分歧。
"""


def build_card_prompt(items: list[dict]) -> str:
    """把同一事件的多条报道拼成一次输入。

    不做摘要压缩：引用需要原文原句，提前裁剪会让模型编造 quote。
    """
    blocks = []
    for i, it in enumerate(items, 1):
        body = (it.get("content") or "")[:2500]
        blocks.append(
            f"【报道 {i}】\n来源：{it['source']}\n站点：{it.get('site') or '未知'}\n"
            f"时间：{it.get('published_at') or '未知'}\n链接：{it['url']}\n"
            f"标题：{it['title']}\n正文：\n{body}"
        )
    return "\n\n".join(blocks)


def build_user_prompt(title: str, content: str | None, source: str) -> str:
    body = (content or "").strip()
    if body:
        body = body[:2500]
        body_block = f"正文：\n{body}"
    else:
        body_block = "正文：（无，只有标题）"
    return f"来源：{source}\n标题：{title}\n{body_block}"
