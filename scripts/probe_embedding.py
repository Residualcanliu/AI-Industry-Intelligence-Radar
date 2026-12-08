"""探测可用的向量化后端。

三个候选，谁能用用谁：
  1. Cloudflare Workers AI（OpenAI 兼容端点，内置 bge-m3，免费额度）
  2. 百度千帆（bce-v3 密钥，bge 系列）
  3. 本地 fastembed（无需网络与密钥，兜底）

只打印状态与维度，绝不打印密钥。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import httpx  # noqa: E402

from app import config  # noqa: E402
from app.config import _load_dotenv  # noqa: E402

_load_dotenv()

SAMPLE = "DeepMind 发布 Gemini Robotics 2.5 机器人模型"


def _show(name: str, status: int, body: str) -> None:
    body = body.replace("\n", " ")[:190]
    print(f"{name:<30} {status} {body}")


def probe_cloudflare() -> None:
    base = os.getenv("CLOUDFLARE_AI_BASE", "")
    token = os.getenv("CLOUDFLARE_API_TOKEN", "")
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
    if not token:
        print("cloudflare                     未配置 token，跳过")
        return
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    cases = [
        ("cf /ai/v1 @cf/baai/bge-m3", f"{base}/embeddings",
         {"model": "@cf/baai/bge-m3", "input": [SAMPLE]}),
        ("cf /ai/v1 @cf/baai/bge-large-en", f"{base}/embeddings",
         {"model": "@cf/baai/bge-large-en-v1.5", "input": ["test text"]}),
        ("cf /ai/run @cf/baai/bge-m3",
         f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/baai/bge-m3",
         {"text": [SAMPLE]}),
    ]
    for name, url, body in cases:
        try:
            r = httpx.post(url, headers=headers, json=body, timeout=40)
            _show(name, r.status_code, r.text)
        except Exception as e:  # noqa: BLE001
            print(f"{name:<30} ERR {type(e).__name__} {str(e)[:70]}")


def probe_baidu() -> None:
    key = os.getenv("BAIDU_API_KEY", "")
    base = os.getenv("BAIDU_BASE", "")
    if not key:
        print("baidu                           未配置 key，跳过")
        return
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    for model in ("bge-large-zh", "embedding-v1", "bge_m3"):
        try:
            r = httpx.post(
                f"{base}/embeddings",
                headers=headers,
                json={"model": model, "input": [SAMPLE]},
                timeout=40,
            )
            _show(f"baidu {model}", r.status_code, r.text)
        except Exception as e:  # noqa: BLE001
            print(f"baidu {model:<24} ERR {type(e).__name__} {str(e)[:60]}")


def probe_local() -> None:
    try:
        import numpy as np
        from fastembed import TextEmbedding
    except ImportError:
        print("local fastembed                 未安装，跳过")
        return
    try:
        model = TextEmbedding("BAAI/bge-small-zh-v1.5")
    except Exception as e:  # noqa: BLE001
        print(f"local fastembed                 模型加载失败 {type(e).__name__} {str(e)[:70]}")
        return
    vecs = [np.array(v) for v in model.embed([SAMPLE, "谷歌推出机器人模型 Gemini Robotics", "中午吃什么"])]
    dot = lambda a, b: float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))  # noqa: E731
    print(f"local fastembed                 维度 {len(vecs[0])} "
          f"同事件 {dot(vecs[0], vecs[1]):.3f} 无关 {dot(vecs[0], vecs[2]):.3f}")


if __name__ == "__main__":
    print(f"deepseek key: {'已配置' if config.DEEPSEEK_API_KEY else '未配置'}")
    probe_cloudflare()
    probe_baidu()
    if "--local" in sys.argv:
        probe_local()
