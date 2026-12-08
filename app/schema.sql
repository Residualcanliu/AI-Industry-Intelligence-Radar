-- AI Radar 数据库结构（SQLite）
-- 设计原则：raw_item 是"事实层"，只增不改；extracted / event 是"理解层"，可重建。
-- 这样 LLM 换 prompt、换模型时，删掉理解层重跑即可，原始数据不用重抓。

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 每个源的增量游标。cursor 只在一次采集完整成功后才推进。
CREATE TABLE IF NOT EXISTS source_state (
    source       TEXT PRIMARY KEY,
    cursor       TEXT,              -- HN: max(id) 字符串；RSS/Atom: 最新 published ISO
    last_run_at  TEXT,
    last_ok_at   TEXT,
    last_error   TEXT,
    total_items  INTEGER DEFAULT 0  -- 累计入库条数，用于算压缩比
);

-- 原始条目（事实层）
CREATE TABLE IF NOT EXISTS raw_item (
    id              INTEGER PRIMARY KEY,
    source          TEXT NOT NULL,
    external_id     TEXT NOT NULL,
    url             TEXT NOT NULL,
    url_norm        TEXT NOT NULL,     -- 规范化后，去重用
    title           TEXT NOT NULL,
    content         TEXT,              -- 正文；抓不到时退化为 RSS 摘要
    content_len     INTEGER DEFAULT 0,
    content_quality TEXT NOT NULL DEFAULT 'title_only',
                                       -- full / rss_summary / abstract / title_only
    published_at    TEXT,              -- ISO8601 UTC
    ts_fixed        INTEGER DEFAULT 0, -- 1 表示入库前做过时区校正
    fetched_at      TEXT NOT NULL,
    simhash         INTEGER,           -- 64 位内容指纹
    meta            TEXT,              -- JSON：源特有字段（HN 的 score / comments 等）
    dup_of          INTEGER REFERENCES raw_item(id),  -- 同一事件的其他来源条目
    status          TEXT NOT NULL DEFAULT 'new',
                    -- new/extracted/rejected/embedded/clustered
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(source, external_id)
);

CREATE INDEX IF NOT EXISTS idx_raw_urlnorm   ON raw_item(url_norm);
CREATE INDEX IF NOT EXISTS idx_raw_published ON raw_item(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_raw_status    ON raw_item(status);
CREATE INDEX IF NOT EXISTS idx_raw_simhash   ON raw_item(simhash);

-- 结构化抽取结果（理解层，可重建）
CREATE TABLE IF NOT EXISTS extracted (
    raw_id       INTEGER PRIMARY KEY REFERENCES raw_item(id) ON DELETE CASCADE,
    topic        TEXT,
    entities     TEXT,     -- JSON 数组
    key_claim    TEXT,
    event_type   TEXT,     -- 模型发布 / 产品上线 / 融资并购 / 研究论文 / 政策监管 / 其他
    importance   INTEGER,  -- 1-5
    relevance    REAL,     -- 0-1
    thread_key   TEXT,     -- 主体归一化后的线索键，同键的事件串成时间线
    embedding    BLOB,     -- float32 * 1024
    model        TEXT,
    tokens_in    INTEGER DEFAULT 0,
    tokens_out   INTEGER DEFAULT 0,
    extracted_at TEXT
);

-- 事件（理解层，可重建）
CREATE TABLE IF NOT EXISTS event (
    id            INTEGER PRIMARY KEY,
    title         TEXT NOT NULL,
    summary       TEXT,           -- 一句话事实：发生了什么
    why_it_matters TEXT,          -- 1-2 句：为什么值得关心
    importance    INTEGER DEFAULT 0,
    first_seen    TEXT,
    last_updated  TEXT,
    source_count  INTEGER DEFAULT 0,
    timeline      TEXT,           -- JSON：[{ts, text, source, url}] 事件演进
    disagreements TEXT,           -- JSON：[{claim, sides:[{source,quote,url}], note}]
    dirty         INTEGER DEFAULT 0,  -- 1 = 有新成员并入，卡片待重建
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_event_seen ON event(last_updated DESC);

CREATE TABLE IF NOT EXISTS event_item (
    event_id INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
    raw_id   INTEGER NOT NULL REFERENCES raw_item(id) ON DELETE CASCADE,
    PRIMARY KEY (event_id, raw_id)
);

-- 评测标注：判断两条是否同一事件
CREATE TABLE IF NOT EXISTS annotation (
    a_id  INTEGER NOT NULL,
    b_id  INTEGER NOT NULL,
    label INTEGER NOT NULL,   -- 1 同事件 / 0 不同
    note  TEXT,
    PRIMARY KEY (a_id, b_id)
);

-- 成本账本：每一次 LLM 调用都要落一行，成本面板直接聚合这张表
CREATE TABLE IF NOT EXISTS llm_call (
    id         INTEGER PRIMARY KEY,
    ts         TEXT NOT NULL DEFAULT (datetime('now')),
    stage      TEXT NOT NULL,   -- extract / judge / summarize / embed
    model      TEXT NOT NULL,
    tokens_in  INTEGER DEFAULT 0,
    tokens_out INTEGER DEFAULT 0,
    cache_hit  INTEGER DEFAULT 0,
    cost_cny   REAL DEFAULT 0,
    ref_id     INTEGER          -- 关联的 raw_id 或 event_id
);

CREATE INDEX IF NOT EXISTS idx_llm_ts ON llm_call(ts);
