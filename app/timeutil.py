"""时间统一：所有入库时间都带 UTC 偏移。

为什么要有这个模块：

库里同一个字段出现过两种写法——`2026-12-08T21:05:36` 和 `2026-12-08T21:05:36+00:00`。
来源是部分 feed 与搜索接口返回的时间不带时区，原样写入后就变成"裸时间"。
后果不是报错，而是排序和窗口判定在边界上出错：字符串比较时带偏移的更长，
会被当成"更晚"，两个相差几分钟的事件顺序可能反掉。

约定：入库一律 `+00:00`，读取时再按需转本地时区。裸时间按 UTC 解释
——feedparser 的 `published_parsed` 本身就是 UTC 结构，搜索接口返回的也是 GMT。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

_NAIVE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?$")


def now_iso() -> str:
    """当前时间，带 UTC 偏移，精确到秒。"""
    return datetime.now(UTC).isoformat(timespec="seconds")


def to_utc_iso(value: str | datetime | None) -> str | None:
    """把任意时间表示统一成带偏移的 ISO 字符串。

    解析不出来就返回原样（不为了一条脏数据把整批写挂），
    但会保留字符串，方便事后查。
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat(timespec="seconds")

    s = str(value).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return s
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def is_naive_iso(value: str | None) -> bool:
    """判断是否是"裸时间"（没有时区信息）。"""
    return bool(value and _NAIVE.match(str(value).strip()))
