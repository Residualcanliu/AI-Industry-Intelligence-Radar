"""站点标识。

"几家报道"这个数字必须可解释、可复核，所以用**域名**而不是媒体名：
媒体名来自搜索接口，时有时无、写法不一（"InfoQ" / "InfoQ.cn" / "infoq"），
域名则是 URL 里客观存在的东西。

代价是同一集团的中英文站会算两家（infoq.cn 与 infoq.com）。
这个代价可以接受——它们确实是两个站点、两批编辑、两套内容。
"""

from __future__ import annotations

from urllib.parse import urlsplit


def host_of(url: str) -> str:
    """取归一化域名：小写、去 www、去端口。取不到就返回空串。"""
    if not url:
        return ""
    try:
        host = urlsplit(url).netloc.lower()
    except ValueError:
        return ""
    if "@" in host:
        host = host.rsplit("@", 1)[-1]
    host = host.split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    return host


# 抓不到正文的站点，直接放弃，不要调付费兜底。
#
# 依据（2026-12 实测 18 个 url）：
#   zhuanlan.zhihu.com   403 反爬，换 Chrome UA、加 Referer 均无效，付费兜底也拿不到
#   reddit.com           本地超时；付费兜底同样 0 字
#   docs.cloud.google.com 网络层不通
# 这三类占失败样本的 82%，都是"外部条件不具备"，不是抽取算法的问题。
#
# 后果：以前每个失败 url 都会调一次 DeepSeek Fetch（¥0.005），白花。
UNFETCHABLE = (
    "zhuanlan.zhihu.com",
    "zhihu.com",
    "reddit.com",
    "docs.cloud.google.com",
)


def is_unfetchable(url_or_host: str) -> bool:
    """判断这个站点是否值得尝试抓取。"""
    host = host_of(url_or_host) if "://" in url_or_host else url_or_host
    return any(host == d or host.endswith("." + d) for d in UNFETCHABLE)
