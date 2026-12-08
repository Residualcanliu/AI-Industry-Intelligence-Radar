# AI Radar —— 事件级 AI 行业情报雷达

> 项目方案 v1 · 2026-12-07
> 定位：简历项目（投 AI 应用开发方向）· 周期 14 天 · 每天约 2 小时
> 交付：开源仓库 + 在线 demo

---

## 1. 为什么不做"照抄版"

原参考项目（yupi-hot-monitor）是公开教程，功能清单可被面试官一眼认出。它的问题：

1. **指标不可复现**："90% 代码由 AI 生成""提升 5 倍""召回率提升 300%"没有测量口径，一追问即失效。
2. **技术选型有硬伤**：Cheerio 只能解析静态 HTML，抓不到 JS 渲染页面；Socket.io 在单机场景属过度设计；OpenRouter 中转不如直连 DeepSeek。
3. **产出形态停在"条目"层**：20 条链接 + 20 段摘要，这是所有同类工具的默认形态，不构成差异化。

**本项目的差异化命题**：不做"热点条目流"，做**事件**。同一个事件被多家媒体报道时，用户要的是"发生了什么、进展到哪、谁说的不一样"，而不是 20 条重复链接。

---

## 2. 三个必须守住的亮点

只要这四条成立，其余全部可以砍。每条都对应一个可测指标。

| 亮点 | 可测指标 | 面试可追问到什么程度 |
|---|---|---|
| 增量采集 + 内容指纹去重 | 重复抓取率 < 5%；单源增量请求数 vs 全量 | 游标怎么维护、URL 规范化处理哪些参数、SimHash 阈值怎么定 |
| 成本分级过滤 | LLM 调用数 / 采集条数 ≈ 12%；单日费用 | 哪一级最省钱、哪一级最该砍、缓存命中率 |
| 事件级聚类 + 人工标注评测 | 事件级 F1；对比关键词基线 | 阈值怎么调、标注口径、失败案例长什么样 |
| MCP Server 分发 | 在 Claude Code / Cursor 中可直接调用 | 协议选 stdio 还是 SSE、工具描述怎么写 |

---

## 3. 技术选型（含"为什么不选"）

### 3.1 已确认的现状（2026-12 核实）

- DeepSeek 模型名 `deepseek-chat` / `deepseek-reasoner` 已于 2026-07-24 弃用。现行模型：`deepseek-flash`（V4.1-Flash，1M 上下文，支持图片）与 `deepseek-v4-pro`。
- 价格（`deepseek-flash`）：输入缓存未命中 ¥1 / 1M，缓存命中 ¥0.02 / 1M，输出 ¥2 / 1M；高峰时段（UTC 01:00–04:00、06:00–10:00 工作日）价格翻倍，其余时段为半价。
- **DeepSeek 没有 embedding 端点**，也无 Batch API、无微调。
- DeepSeek 已开放 Search / Fetch 接口：`POST /v1/tools/search`（支持 `site:` `lang:` `after:` 等操作符）、`POST /v1/tools/fetch`（返回 Markdown）。计费 ¥5 / 1000 次成功请求，约 ¥0.005 一次。

### 3.2 选型表

| 层 | 选择 | 理由 | 不选什么 / 为什么 |
|---|---|---|---|
| 语言/框架 | Python 3.11 + FastAPI | AI 岗位通用；与毕设、现有 agent 项目同栈，可复用 | 不用 Node/Express：本项目的重心在数据与模型，不在前端 |
| HTTP 采集 | httpx（异步 + 连接池） | 比 requests 快，原生 async | 不用 Scrapy：只为 4 个源引入框架属过度设计，且调度逻辑我们本来就要自己写 |
| 解析 | RSS/Atom 解析器 + JSON API 优先 | 官方接口最稳定、合法、免费 | 不用 Cheerio/BeautifulSoup 打主力：动态页抓不到，维护成本高 |
| 正文抽取 | trafilatura | 实测在量子位 1755 字、InfoQ 6562 字，去净导航页脚 | 不用 readability-lxml：中文站点抽不干净；不用 DeepSeek Fetch 打主力：¥75/月 vs 0 |
| 兜底抓取 | DeepSeek Fetch API | 复杂页面直接拿 Markdown，比写 Playwright 便宜且省时（¥0.005/次 vs 数小时调试） | 不用 Playwright 打主力：仅作极端情况备用，避免浏览器依赖拖垮部署 |
| 结构化抽取/摘要 | `deepseek-flash` + JSON Output + Pydantic 校验 | 便宜（¥1/¥2 每百万 token）、1M 上下文可整篇塞 | 不用 `deepseek-v4-pro`：抽取任务不需要推理，贵 3 倍 |
| 事件判定 | `deepseek-flash` 思考模式（仅对 top-k 候选对） | 需要判断力，但调用次数很少 | 不全部用 pro：成本不可控 |
| 向量化 | 硅基流动 `BAAI/bge-m3`（1024 维，免费，OpenAI 兼容） | DeepSeek 无 embedding；bge-m3 中英混排效果好，免费 | 不做本地 ONNX：容器体积和启动时间不划算，API 调用更简单 |
| 存储 | SQLite（WAL）+ numpy 内存计算 | 日增量千级、单实例、单一写者，SQLite 足够 | **不上 pgvector / Milvus**：7 天窗口约 3–5 千条，1024 维暴力余弦在 CPU 上几十毫秒，引入向量库是纯运维负担 |
| 调度 | APScheduler 进程内定时 | 单容器，无需额外中间件 | 不用 Celery + Redis：只有一个定时任务，消息队列没有收益 |
| 实时推送 | SSE | 单向推送，浏览器原生，比 WS 简单 | 不用 Socket.io：为单向流引入双向协议是过度设计 |
| 前端 | 单页 HTML + 原生 JS（FastAPI StaticFiles 托管） | 2 小时能做完，把时间留给数据与评测 | 不做 Next.js 前端：会吃掉 4–5 小时，对 AI 岗位无加分 |
| 部署 | systemd 托管 + Caddy 反代 `radar.gchcanliuweb.xyz` | 已有阿里云 VPS + Caddy，边际成本 0；1.7G 内存不装 Docker 省 100MB 常驻 | 不用 Docker：省内存与一套概念；不用 Vercel / Cloudflare：serverless 无持久盘与常驻进程；不用 cc.cd：境内机器无法用未备案域名上 80/443 |

> 选型表本身就是面试素材。每一行"为什么不选"都是一个能讲 2 分钟的判断过程。

---

## 4. 架构

```
┌─ 采集层 ────────────────────────────────────────────────┐
│  Source Adapter（统一接口，每个源一个实现）              │
│    HackerNews  → Firebase API（id 水位增量）             │
│    arXiv       → Atom API（cs.AI/CL/LG，仅收有代码或会议标注的）│
│    量子位      → RSS + 正文抓取                          │
│    InfoQ 中文  → RSS + 正文抓取                          │
│    Solidot     → RSS 边界补充                            │
│    OpenAI Blog → RSS（7 天窗口裁剪）                     │
│    HF Blog     → hf-mirror 镜像 RSS（7 天窗口裁剪）      │
│    长尾补源    → DeepSeek Search API（site: 定点查询）   │
│  每源 cursor(pubDate/etag/max_id) → 只拉增量             │
│  列表页 → 正文页二次抓取 → trafilatura 抽取正文          │
│  URL 规范化 → 正文 SimHash → 重复则并来源                │
│  时间戳合理性校验（修正时区偏移，记 ts_fixed）           │
│  每域令牌桶限流 · 429/5xx 指数退避 · robots 检查          │
└──────────────────────────────────────────────────────────┘
                          ↓ RawItem
┌─ 理解层 ────────────────────────────────────────────────┐
│  L1 规则粗筛   关键词/来源白名单，零成本（砍掉约 50%）    │
│  L2 结构化抽取 deepseek-flash + JSON Output + Pydantic   │
│                → {topic, entities, key_claim, evidence}  │
│  L3 向量化     bge-m3 → 时间窗内 numpy 余弦召回候选对     │
│  L4 事件判定   deepseek-flash 思考模式，只判 top-k 候选   │
│  L5 事件卡     多源材料合并 → 摘要 / 为什么重要 /        │
│                分歧点 / 原文引用（必须带引用句）          │
└──────────────────────────────────────────────────────────┘
                          ↓ Event
┌─ 交付层 ────────────────────────────────────────────────┐
│  Web 事件流（按重要性排序）+ 事件详情页（时间线）         │
│  SSE 实时更新（新事件推入）                              │
│  MCP Server（stdio）：search_events / get_event_timeline │
│  成本面板：当日 token / 费用 / 缓存命中 / 调用压缩比      │
└──────────────────────────────────────────────────────────┘
          横切：80 条人工标注评测集 · 全链路结构化日志
```

---

## 5. 数据模型（SQLite）

```sql
-- 原始条目
CREATE TABLE raw_item (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,            -- hn / arxiv / hf / reddit / search
  external_id TEXT NOT NULL,       -- 源内 ID
  url TEXT NOT NULL,
  url_norm TEXT NOT NULL,          -- 规范化后，用于去重
  title TEXT NOT NULL,
  content TEXT,                    -- 正文/摘要
  published_at TEXT,
  fetched_at TEXT NOT NULL,
  simhash TEXT,                    -- 内容指纹
  status TEXT DEFAULT 'new',       -- new/filtered/extracted/embedded/clustered
  UNIQUE(source, external_id)
);

-- 结构化抽取结果
CREATE TABLE extracted (
  raw_id INTEGER PRIMARY KEY REFERENCES raw_item(id),
  topic TEXT, entities TEXT,       -- JSON 数组
  key_claim TEXT,
  relevance REAL,                  -- 0-1
  embedding BLOB,                  -- 1024 * float32
  model TEXT, tokens_in INTEGER, tokens_out INTEGER
);

-- 事件
CREATE TABLE event (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  summary TEXT,
  why_it_matters TEXT,
  importance INTEGER,              -- 1-5
  first_seen TEXT, last_updated TEXT,
  source_count INTEGER,
  disagreements TEXT               -- JSON：分歧点 + 引用
);

CREATE TABLE event_item (event_id INTEGER, raw_id INTEGER, PRIMARY KEY(event_id, raw_id));

-- 评测标注
CREATE TABLE annotation (
  a_id INTEGER, b_id INTEGER,
  label INTEGER,                   -- 1 同事件 / 0 不同
  note TEXT, PRIMARY KEY(a_id, b_id)
);

-- 成本
CREATE TABLE llm_call (
  id INTEGER PRIMARY KEY, ts TEXT, stage TEXT,
  model TEXT, tokens_in INTEGER, tokens_out INTEGER,
  cache_hit INTEGER, cost_cny REAL
);
```

---

## 6. 14 天里程碑（每天约 2 小时）

| 天 | 内容 | 产出 | 可砍 |
|---|---|---|---|
| D1 | 项目骨架、数据模型、HN + arXiv 两个源跑通 | 能抓到数据入库 | — |
| D2 | HuggingFace RSS + Reddit，增量游标，URL 规范化 + SimHash 去重 | 四源自动增量 | Reddit |
| D3 | L1 规则粗筛 + L2 DeepSeek 抽取（JSON Output + Pydantic + 重试） | 结构化条目 | — |
| D4 | bge-m3 接入、向量入库、numpy 余弦召回 + 阈值聚类 MVP | 能聚出事件簇 | — |
| D5 | L4 事件判定 + L5 事件卡（摘要/为什么重要/分歧/引用） | 可读事件卡 | 分歧检测 |
| D6 | 标注 80 条（同事件 / 相关性）+ 评测脚本 + 关键词基线 | F1 数字 | — |
| D7 | 缓冲日：补漏、调阈值、修 bug | — | — |
| D8 | FastAPI 接口 + 事件流页面 | 能看的列表 | — |
| D9 | 事件详情页 + 时间线 + 原文引用链接 | 能看的详情 | 时间线 |
| D10 | SSE 实时更新 + 成本面板 | 实时 + 成本可见 | SSE 降级为轮询 |
| D11 | Docker 打包 + VPS 部署 + 定时任务 | 在线可访问 | — |
| D12 | README（架构图/指标/如何跑）+ 中文源接入（DeepSeek Search） | 开源仓库可用 | 中文源 |
| D13 | MCP Server（stdio）暴露 search_events / get_event_timeline | 可被 AI 工具调用 | 可放二期 |
| D14 | demo 录屏、简历条目定稿、复盘文档 | 投递素材 | — |

**时间冗余**：总额约 24 小时，留 4 小时缓冲。若某天超时，按"可砍"列砍，绝不压缩 D3–D6（这四天决定简历有没有数字）。

---

## 7. 指标定义（写进 README，也写进简历）

| 指标 | 定义 | 怎么测 |
|---|---|---|
| 重复抓取率 | 命中 URL 规范化或 SimHash 的条数 / 总抓取条数 | 采集日志聚合 |
| LLM 调用压缩比 | 实际 LLM 调用数 / 采集新增条数 | `llm_call` 表 |
| 单日成本 | `llm_call.cost_cny` 之和 | 成本面板 |
| 事件聚类 F1 | 80 条人工标注的"是否同事件"判定，按 pair 计算 P/R/F1 | 评测脚本 |
| 基线对比 | 关键词 Jaccard ≥ 0.6 的朴素归并，同口径算 F1 | 评测脚本同时跑两套 |
| 抓取延迟 | `published_at` → `fetched_at` 中位数 | SQL 聚合 |

> 数字的真实性来自"有一张能复现的表"。评测脚本必须提交进仓库，`dataset/` 目录放标注文件。

---

## 8. 简历条目（定稿版候选）

> **AI Radar · 事件级 AI 行业情报雷达**（个人项目 / 开源）
> 在线 demo：<链接> ｜ 源码：<GitHub>
>
> 基于 Python + FastAPI + DeepSeek + bge-m3 构建的情报聚合系统，将多源资讯从"条目流"重构为"事件流"，支持事件聚类、时间线与 MCP 工具化分发。
>
> - 设计四级成本过滤管线（规则粗筛 → 结构化抽取 → 向量召回 → 模型判定），LLM 调用量压缩至采集条目的 12%，单日模型成本控制在 ¥X 内，缓存命中率 Y%
> - 实现增量采集与双层去重（URL 规范化 + 正文 SimHash），重复抓取率降至 Z% 以下，四源日均 3k 条仅触发约 360 次模型调用
> - 提出"向量召回 + 模型判定"两阶段事件聚类，在 80 条人工标注集上事件级 F1 达 0.8x，优于关键词归并基线 0.xx
> - 将查询能力封装为 MCP Server，可在 Claude Code / Cursor 中直接调用，无需自建前端即可复用

注意：不加"90% 代码由 AI 生成"这类表述，2026 年写法上已不加分，且会引出"你是否真的会写"的质疑。

---

## 9. 风险与预案

| 风险 | 预案 |
|---|---|
| 免费 embedding 限速触发 429 | 批量请求（每次 16 条）+ 指数退避 + 本地缓存已向量化文本的 hash |
| 聚类阈值难调，F1 上不去 | 先固定阈值跑通，再网格搜索 0.72–0.86；失败案例写进 README，本身就是诚实的加分项 |
| 标注 80 条耗时超预期 | 降到 50 条，但必须保留基线对比（没有 baseline 的 F1 没有意义） |
| VPS 部署卡住 | 本地 Docker 先跑通，部署可延到 D13，不影响核心产出 |
| 时间整体超支 | 砍 SSE、砍时间线、砍中文源，保 D3–D6 |

---

## 10. 二期（不做进本期，但可以聊）

- 关键词订阅 + 邮件推送
- 多用户与权限
- 与现有知识库 agent 打通：事件卡自动沉淀为知识条目，形成"采集 → 沉淀 → 检索"闭环
- 对比实验：自建采集 vs DeepSeek Search 的覆盖面与时效性差异

---

## 11. 决策记录

| 日期 | 决策 | 理由 |
|---|---|---|
| 12-07 | 命题从"热点条目流"改为"事件流" | 条目流是同类工具默认形态，无差异化 |
| 12-07 | 押金不上向量数据库，用 numpy 暴力余弦 | 7 天窗口 3–5 千条，1024 维在 CPU 上几十毫秒，引入向量库是纯运维负担 |
| 12-07 | 前端用单页原生 JS，不用 Next.js | 2 周周期内每 1 小时都要花在 AI 管线上 |
| 12-07 | 源清单重排：Reddit / huggingface.co 直连不可达 | 实测 502，见 `docs/D1-probe-report.md` |
| 12-07 | 引入 trafilatura 做正文抽取 | RSS 的 description 只有 7–14 字，实测抽取 1755/6562/524 字 |
| 12-07 | arXiv 只收"有代码链接或 comment 标注会议/热度"的条目 | 三个分类日均 300–500 篇，占总量 70% 以上，全收会把事件池退化成论文列表；门槛用规则做，不花 LLM 成本 |
| 12-07 | 部署定为阿里云 VPS + systemd + Caddy，不用 Docker / Vercel / Cloudflare | 机器已有（2 核 / 1.7G / 40G），边际成本 0；Cloudflare Workers 免费层跑不了 lxml（trafilatura 依赖），Containers 要 $5/月且磁盘非持久；Docker 在本机省不出收益还多占 100MB |
| 12-07 | demo 域名用 `radar.gchcanliuweb.xyz`，不用 `cc.cd` | 二级域名继承主域名备案，无需重新备案；`cc.cd` 为境外未备案域名，在境内机器上无法通过 80/443 提供服务，且可能触发账号备案核查 |

