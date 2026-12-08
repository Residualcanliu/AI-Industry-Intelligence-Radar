"""数据模型。

两种类型分工（对应之前讲过的区别）：
  - FetchedItem：dataclass，适配器与管线之间传参，来源可信，不做校验。
  - RawItemIn：Pydantic，入库前的边界守卫，字段缺失或类型不对立刻抛错。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel, field_validator


@dataclass(slots=True)
class FetchedItem:
    source: str
    external_id: str
    title: str
    url: str
    published_at: datetime | None = None
    content: str | None = None
    content_quality: str = "title_only"
    ts_fixed: bool = False
    extra: dict = field(default_factory=dict)


class RawItemIn(BaseModel):
    """入库前的最后一道校验。"""

    source: str
    external_id: str
    url: str
    title: str
    published_at: datetime | None = None
    content: str | None = None

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("标题为空")
        return v

    @field_validator("external_id")
    @classmethod
    def id_not_blank(cls, v: str) -> str:
        v = str(v).strip()
        if not v:
            raise ValueError("外部 ID 为空")
        return v
