"""向量化层。

主用 Cloudflare Workers AI 的 `@cf/baai/bge-m3`（OpenAI 兼容端点，免费额度），
备用百度千帆 `bge-large-zh`。两者都走同一个 HTTP 形状，所以只需一个函数。

为什么不用本地 ONNX 模型：VPS 只有 1.7G 内存、2 核，bge-m3 的 ONNX 版本
加载后常驻约 400M，还要吃 CPU；而这条路是免费的远程调用，批量化后
367 条的耗时只有几秒，没有理由占着内存。

向量存成 float32 二进制。367 条 × 1024 维 × 4 字节 ≈ 1.5MB，SQLite 完全装得下。
"""

from __future__ import annotations

import os
import time

import httpx
import numpy as np

from . import config

BATCH_SIZE = 32
MAX_RETRIES = 3


class EmbeddingError(RuntimeError):
    pass


def _cloudflare(texts: list[str]) -> np.ndarray:
    base = os.getenv("CLOUDFLARE_AI_BASE", "")
    token = os.getenv("CLOUDFLARE_API_TOKEN", "")
    if not base or not token:
        raise EmbeddingError("未配置 CLOUDFLARE_AI_BASE / CLOUDFLARE_API_TOKEN")
    resp = httpx.post(
        f"{base}/embeddings",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"model": "@cf/baai/bge-m3", "input": texts},
        timeout=60,
    )
    _raise_for(resp)
    data = resp.json().get("data") or []
    if len(data) != len(texts):
        raise EmbeddingError(f"返回条数不符：请求 {len(texts)}，返回 {len(data)}")
    return np.array([d["embedding"] for d in data], dtype=np.float32)


def _baidu(texts: list[str]) -> np.ndarray:
    base = os.getenv("BAIDU_BASE", "")
    key = os.getenv("BAIDU_API_KEY", "")
    if not base or not key:
        raise EmbeddingError("未配置 BAIDU_BASE / BAIDU_API_KEY")
    resp = httpx.post(
        f"{base}/embeddings",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": "bge-large-zh", "input": texts},
        timeout=60,
    )
    _raise_for(resp)
    data = resp.json().get("data") or []
    return np.array([d["embedding"] for d in data], dtype=np.float32)


PROVIDERS = {"cloudflare": _cloudflare, "baidu": _baidu}
DEFAULT_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "cloudflare")


def _raise_for(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    # 只截断错误信息，绝不把请求头（含密钥）带进异常
    raise EmbeddingError(f"HTTP {resp.status_code}: {resp.text[:200]}")


def embed_texts(texts: list[str], provider: str | None = None) -> np.ndarray:
    """批量取向量。返回 (n, dim) 的 float32 矩阵。"""
    provider = provider or DEFAULT_PROVIDER
    fn = PROVIDERS.get(provider)
    if fn is None:
        raise EmbeddingError(f"未知 provider: {provider}")

    out: list[np.ndarray] = []
    for start in range(0, len(texts), BATCH_SIZE):
        chunk = texts[start : start + BATCH_SIZE]
        last: Exception | None = None
        for attempt in range(MAX_RETRIES):
            try:
                out.append(fn(chunk))
                break
            except (EmbeddingError, httpx.HTTPError) as e:
                last = e
                if attempt < MAX_RETRIES - 1:
                    time.sleep(0.8 * (attempt + 1))
        else:
            raise EmbeddingError(f"批次 {start} 连续失败: {last}") from last
    return np.vstack(out) if out else np.zeros((0, config.EMBEDDING_DIM), dtype=np.float32)


def to_blob(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def cosine_matrix(mat: np.ndarray) -> np.ndarray:
    """一次算完 n×n 余弦相似度。

    先做 L2 归一化，再用矩阵乘。n≈500 时约 20MB 中间量，CPU 上几十毫秒——
    这就是"不上向量数据库"的依据，不需要额外论证。
    """
    norm = np.linalg.norm(mat, axis=1, keepdims=True)
    norm[norm == 0] = 1.0
    unit = mat / norm
    return unit @ unit.T
