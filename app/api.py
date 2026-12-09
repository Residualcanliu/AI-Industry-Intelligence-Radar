"""HTTP 接口：给前端用的只读 JSON API。

只做五件事：列表、详情、线索、源清单、总览。全部 GET，没有写入。
查询逻辑在 app/queries.py，与 MCP 共用一份口径。

启动：
    uvicorn app.api:app --host 127.0.0.1 --port 8756
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from . import config, queries

app = FastAPI(
    title="AI Industry Intelligence Radar API",
    version="0.1.0",
    description="事件级 AI 热点：把同一件事的多家报道合并成一张卡片，标出各家说法不一致的地方。",
)

# 开发期允许本地前端直连；生产走同源反代（next.config.js rewrites），这里只是兜底
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


def _connect() -> sqlite3.Connection:
    path = Path(config.DB_PATH)
    if not path.exists():
        raise HTTPException(status_code=503, detail="事件库未就绪：找不到数据库文件")
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _cache(seconds: int = 300) -> dict[str, str]:
    """数据每天才更新一次，让浏览器和 CDN 缓存五分钟没有副作用。"""
    return {"Cache-Control": f"public, max-age={seconds}"}


WEB_INDEX = Path(__file__).resolve().parent.parent / "web" / "index.html"


@app.get("/", include_in_schema=False)
def index():
    """根路径返回临时前端页面。

    web/index.html 是自己用的极简页面，等正式前端上线后整体替换。
    文件不在时退回 JSON 自述，不至于 404。
    """
    if WEB_INDEX.exists():
        return FileResponse(WEB_INDEX, media_type="text/html; charset=utf-8")
    return api_info()


@app.get("/api/info")
def api_info():
    """接口自述，给机读用的。"""
    return {
        "service": "AI Industry Intelligence Radar",
        "version": app.version,
        "description": "事件级 AI 热点：同一件事的多家报道合并成一张卡片，标出各家说法不一致的地方。",
        "endpoints": [
            "GET /api/events?window=7d&sort=heat&page=1&page_size=20",
            "GET /api/events/{id}",
            "GET /api/threads/{thread_key}?days=30",
            "GET /api/sources",
            "GET /api/stats",
        ],
        "docs": "/docs",
    }


@app.get("/api/events")
def list_events(
    response: Response,
    q: str = Query("", description="关键词，匹配标题、摘要与线索名"),
    window: str = Query("7d", description="24h / 3d / 7d / 30d / all"),
    type: str = Query("", alias="type", description="按事件类型筛选，如 模型发布"),
    sort: str = Query("heat", description="heat / time / sources"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
):
    conn = _connect()
    try:
        data = queries.list_events(conn, q=q, window=window, event_type=type,
                                   sort=sort, page=page, page_size=page_size)
        response.headers.update(_cache())
        return data
    finally:
        conn.close()


@app.get("/api/events/{event_id}")
def get_event(event_id: int, response: Response):
    conn = _connect()
    try:
        data = queries.get_event(conn, event_id)
        if not data:
            raise HTTPException(status_code=404, detail=f"事件 {event_id} 不存在")
        response.headers.update(_cache())
        return data
    finally:
        conn.close()


@app.get("/api/threads/{thread_key}")
def get_thread(
    thread_key: str,
    response: Response,
    days: int = Query(30, ge=1, le=365),
):
    conn = _connect()
    try:
        data = queries.thread_events(conn, thread_key, days=days)
        response.headers.update(_cache())
        return data
    finally:
        conn.close()


@app.get("/api/sources")
def list_sources(response: Response):
    conn = _connect()
    try:
        response.headers.update(_cache(600))
        return queries.sources(conn)
    finally:
        conn.close()


@app.get("/api/stats")
def get_stats(response: Response):
    conn = _connect()
    try:
        response.headers.update(_cache(600))
        return queries.overview(conn)
    finally:
        conn.close()
