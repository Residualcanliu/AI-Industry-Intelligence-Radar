"""数据源适配器的统一契约。

用 Protocol 而不是抽象基类：任何类只要自己写了 name / needs_body / fetch，
就自动符合契约，不需要 import 这个文件去继承。七个源将来加第八个，
新建一个类就行，不用改基类。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from ..fetcher import Fetcher
from ..models import FetchedItem


@runtime_checkable
class SourceAdapter(Protocol):
    name: str
    needs_body: bool  # 是否需要二次抓正文页

    async def fetch(
        self,
        fetcher: Fetcher,
        cursor: str | None,
        known: Callable[[str], bool] | None = None,
    ) -> tuple[list[FetchedItem], str | None]:
        """返回 (本次新增条目, 新游标)。

        `known`：判断某个 external_id 是否已入库。有这个钩子，
        适配器就能在**发请求之前**跳过已知条目——HN 这类 N+1 接口
        尤其需要，否则每轮都要把榜单上几百条重新拉一遍。

        返回的游标为 None 表示"不要推进"——采集异常或榜单类源
        （顺序不是时间序）都会返回 None。
        """
        ...
