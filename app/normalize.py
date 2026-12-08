"""规范化工具：URL、内容指纹、时间戳。

这三样东西是"重复抓取率"和"时间线正确性"这两个指标的地基，
所以单独成模块，并且每一件都有单元测试兜着。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import md5
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import config

# 需要剔除的追踪参数。InfoQ 的 RSS 里就有 utm_source=rss，页面里没有，
# 不去掉就会被当成两篇不同文章。
TRACKING_PARAMS = {
    "ref", "source", "spm", "from", "share", "share_source",
    "fbclid", "gclid", "yclid", "_ga", "mc_cid", "mc_eid",
}
TRACKING_PREFIXES = ("utm_",)


def normalize_url(url: str) -> str:
    """把同一个资源的各种写法收敛成一个字符串。

    做五件事：去首尾空白、host 小写、去 www 前缀、去追踪参数、
    去 fragment 与结尾斜杠。参数按字母序排，保证顺序不影响结果。
    """
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        url = "https:" + url
    if not re.match(r"^https?://", url, re.I):
        return url  # 相对路径或协议不认识的，原样返回

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    if netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]
    if netloc.startswith("www."):
        netloc = netloc[4:]

    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k not in TRACKING_PARAMS and not k.lower().startswith(TRACKING_PREFIXES)
    ]
    query = urlencode(sorted(kept))

    path = parts.path
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    return urlunsplit((scheme, netloc, path, query, ""))


# ---------------------------------------------------------------- SimHash


_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+")


def _tokens(text: str) -> list[str]:
    """中英混排的粗粒度切分：汉字单字 + 英文数字整词。

    正文去重不需要分词器，单字 + 词已经足够稳定；
    引入 jieba 只会增加依赖和冷启动时间。
    """
    return _TOKEN_RE.findall(text or "")


def simhash64(text: str) -> int:
    """64 位内容指纹。文本越像，指纹的汉明距离越小。"""
    weights = [0] * 64
    toks = _tokens(text)
    if not toks:
        return 0
    for tok in toks:
        h = int.from_bytes(md5(tok.encode("utf-8")).digest()[:8], "big")
        for i in range(64):
            weights[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(64):
        if weights[i] > 0:
            out |= 1 << i
    return out


_U64 = 1 << 64


def to_signed64(v: int) -> int:
    """SQLite 的 INTEGER 是有符号 64 位，超出 2^63 会 OverflowError。

    指纹本身是无符号 64 位，所以入库前转成有符号，读出来再转回去。
    """
    v &= _U64 - 1
    return v - _U64 if v >= (_U64 >> 1) else v


def to_unsigned64(v: int) -> int:
    return v + _U64 if v < 0 else v


# ---------------------------------------------------------------- 时间戳


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_rfc822(s: str | None) -> datetime | None:
    """RSS 2.0 的 pubDate。"""
    if not s:
        return None
    try:
        return _ensure_utc(parsedate_to_datetime(s.strip()))
    except (TypeError, ValueError):
        return None


def parse_iso(s: str | None) -> datetime | None:
    """Atom 的 published / updated。"""
    if not s:
        return None
    try:
        return _ensure_utc(datetime.fromisoformat(s.strip().replace("Z", "+00:00")))
    except ValueError:
        return None


def from_unix(v: float | int | None) -> datetime | None:
    if v is None:
        return None
    try:
        return datetime.fromtimestamp(float(v), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def fix_timestamp(
    dt: datetime | None, now: datetime | None = None
) -> tuple[datetime | None, bool, str]:
    """时间戳合理性校验。

    返回 (修正后的时间, 是否修正过, 处置结果)。
    处置结果：
      keep   —— 正常
      fixed  —— 明显是时区标错（D1 实测 InfoQ 把北京时间标成 GMT，超前 8 小时）
      reject —— 太旧，说明是历史数据混进来了（全量 feed 首灌的典型问题）
    """
    now = now or datetime.now(timezone.utc)
    now = _ensure_utc(now)
    if dt is None:
        return None, False, "keep"

    if dt > now + timedelta(hours=config.TS_FUTURE_TOLERANCE_H):
        # 先按最可疑的 +8 偏移矫正，再复查一次是否落回合理区间
        shifted = dt - timedelta(hours=8)
        if shifted <= now + timedelta(hours=config.TS_FUTURE_TOLERANCE_H):
            return shifted, True, "fixed"
        return dt, False, "keep"

    if dt < now - timedelta(days=config.TS_MAX_AGE_DAYS):
        return dt, False, "reject"

    return dt, False, "keep"
