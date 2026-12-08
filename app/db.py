"""SQLite 访问层。

为什么不用 ORM：5 张表、查询都很简单，直接写 SQL 更清楚，
也少一层要理解的东西。这里只做三件事：连接、建表、常用读写。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from . import config
from .normalize import to_unsigned64

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path | None = None) -> Path:
    """幂等建表，可以反复调用。"""
    path = Path(db_path or config.DB_PATH)
    # 注意：不能写成 `with connect(path) as conn` —— Connection 的上下文管理器
    # 只负责提交/回滚，不会关闭连接，句柄会泄漏（Windows 上表现为文件删不掉）。
    conn = connect(path)
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()
    return path


def _migrate(conn: sqlite3.Connection) -> None:
    """极简迁移：只做"加列"这一件事。

    生产项目该用 Alembic，但这个项目只有一个人、一个环境，
    为加两列引入迁移框架不划算。列一旦加过就跳过，可重复执行。
    """
    wanted = {
        "extracted": [
            ("event_type", "TEXT"),
            ("importance", "INTEGER"),
            ("thread_key", "TEXT"),
        ],
        "event": [
            ("timeline", "TEXT"),
            ("dirty", "INTEGER DEFAULT 0"),
        ],
    }
    for table, columns in wanted.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if not existing:
            continue
        for name, ddl in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


@contextmanager
def session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------- 游标


def get_cursor(conn: sqlite3.Connection, source: str) -> str | None:
    row = conn.execute(
        "SELECT cursor FROM source_state WHERE source = ?", (source,)
    ).fetchone()
    return row["cursor"] if row else None


def save_cursor(
    conn: sqlite3.Connection,
    source: str,
    cursor: str | None,
    *,
    ok: bool = True,
    error: str | None = None,
    added: int = 0,
) -> None:
    """只有采集成功才推进 cursor，失败时保留旧值，避免丢数据。"""
    conn.execute(
        """
        INSERT INTO source_state (source, cursor, last_run_at, last_ok_at, last_error, total_items)
        VALUES (?, ?, datetime('now'), CASE WHEN ? THEN datetime('now') ELSE NULL END, ?, ?)
        ON CONFLICT(source) DO UPDATE SET
            cursor      = COALESCE(excluded.cursor, source_state.cursor),
            last_run_at = excluded.last_run_at,
            last_ok_at  = CASE WHEN ? THEN excluded.last_run_at ELSE source_state.last_ok_at END,
            last_error  = excluded.last_error,
            total_items = source_state.total_items + excluded.total_items
        """,
        (source, cursor, ok, error, added, ok),
    )


# ---------------------------------------------------------------- 去重


def find_duplicate(
    conn: sqlite3.Connection, url_norm: str, simhash: int | None
) -> tuple[int, str] | None:
    """返回 (已存在条目 id, 命中方式)。

    两级去重：
      1) URL 规范化后完全相同 —— 最可靠，也最常见（同一篇文章的追踪参数不同）
      2) 内容指纹汉明距离 <= 阈值 —— 抓得到转载、镜像
    只回溯最近 N 条，避免全表扫描。
    """
    row = conn.execute(
        "SELECT id FROM raw_item WHERE url_norm = ? LIMIT 1", (url_norm,)
    ).fetchone()
    if row:
        return int(row["id"]), "url"

    if simhash is None:
        return None

    rows = conn.execute(
        "SELECT id, simhash FROM raw_item WHERE simhash IS NOT NULL "
        "ORDER BY id DESC LIMIT ?",
        (config.SIMHASH_LOOKBACK,),
    ).fetchall()
    for r in rows:
        if _hamming64(to_unsigned64(int(r["simhash"])), simhash) <= config.SIMHASH_HAMMING_MAX:
            return int(r["id"]), "simhash"
    return None


def _hamming64(a: int, b: int) -> int:
    return bin((a ^ b) & 0xFFFFFFFFFFFFFFFF).count("1")
