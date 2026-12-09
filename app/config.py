"""全局配置。

原则：所有可调参数集中在这里，不散落在业务代码里。
换一台机器（1.7G 内存 vs 16G 开发机）只改这一个文件。
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """读取项目根目录的 .env。

    不引入 python-dotenv 之外的依赖；解析失败就静默跳过，
    让"没有 .env"和"有 .env"都能跑（CI 里通常走真实环境变量）。
    """
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        # 已存在的真实环境变量优先，便于部署时覆盖
        os.environ.setdefault(key, value)


_load_dotenv()

DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.getenv("AI_RADAR_DB", str(DATA_DIR / "radar.db")))

# 用浏览器 UA，不用带 bot 标记的串。
# 实测：带 "bot/compatible" 与自家网址的 UA，掘金等站会返回反爬页而不是 feed。
# 我们只抓公开内容、已做同域限流（fetcher.py），这里遵循行业常规做法。
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 强制 IPv4。阿里云等机房常无 IPv6，而部分站点（V2EX 等）的 AAAA 记录会先被尝试，
# 结果报 "Network is unreachable"，看起来像被墙，其实是网络栈不匹配。
FORCE_IPV4 = True

# 首灌时间窗：只收最近 N 天的条目。
# HF 镜像 feed 里有 2020 年的数据，不裁剪首日就会产生上千次 LLM 调用。
FIRST_RUN_WINDOW_DAYS = int(os.getenv("FIRST_RUN_WINDOW_DAYS", "7"))

# 时间戳合理性（D1 探测发现 InfoQ 把北京时间标成 GMT，超前 8 小时）
TS_FUTURE_TOLERANCE_H = 2
TS_MAX_AGE_DAYS = 400

# 限流：HTTP 层并发与正文抽取并发必须分开设置。
# 前者是 IO 等待，可以高；后者是 CPU 计算，2 核机器上给 2 就够。
PER_DOMAIN_CONCURRENCY = int(os.getenv("PER_DOMAIN_CONCURRENCY", "5"))
BODY_EXTRACT_WORKERS = int(os.getenv("BODY_EXTRACT_WORKERS", "2"))
PER_DOMAIN_MIN_INTERVAL = float(os.getenv("PER_DOMAIN_MIN_INTERVAL", "0.15"))
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "25"))
HTTP_RETRIES = int(os.getenv("HTTP_RETRIES", "3"))

# 近重复判定阈值（SimHash 汉明距离，64 位指纹）
SIMHASH_HAMMING_MAX = 3
# 每次去重时回溯多少条历史记录的指纹来比对
SIMHASH_LOOKBACK = 500

# ---- LLM（D3 起使用）----
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
# 2026-07-24 起 deepseek-chat / deepseek-reasoner 已弃用，现行模型名为：
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
DEEPSEEK_PRO_MODEL = os.getenv("DEEPSEEK_PRO_MODEL", "deepseek-v4-pro")

# ---- 向量（D4 起使用）----
# DeepSeek 官方无 embedding 端点，用硅基流动的 bge-m3（1024 维，免费）
EMBEDDING_API_KEY = os.getenv("SILICONFLOW_API_KEY", "")
EMBEDDING_BASE_URL = "https://api.siliconflow.cn/v1"
EMBEDDING_MODEL = "BAAI/bge-m3"
EMBEDDING_DIM = 1024
