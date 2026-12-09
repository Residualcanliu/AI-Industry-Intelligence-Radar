# 接口协议 v1

给前端的只读 JSON API。**没有写入、没有鉴权、没有用户系统**——数据由后端每天批量生成，前端只负责展示。

- 本地开发：`http://127.0.0.1:8756`
- 生产（待部署）：`https://radar.gchcanliuweb.xyz`
- 编码：UTF-8；时间：ISO 8601（带时区，如 `2026-12-08T21:05:36`；只有日期的字段是 `2026-12-08`）
- 字段命名：`snake_case`，与返回 JSON 一一对应，不做驼峰转换

---

## 0. 怎么开始

三步，不用等接口上线：

1. **读第 6 节字段语义**（5 分钟）。重点看三件事：`heat` 怎么来的、`source_count` 按域名去重、`timeline` 已经是最近在前。
2. **拿 `docs/sample_events.json` 写页面**。它是真实数据，字段与接口逐字段一致，直接 `import` 就能渲染。
3. **接口上线后只改一处**：把数据来源从本地 JSON 换成 `fetch('/api/events')`。页面结构不用动。

```ts
// 开发期
import events from '../docs/sample_events.json'

// 上线后
const events = await fetch('/api/events').then(r => r.json())
```

**现在接口还没部署**，不要在代码里写死远程地址；留一个 `const BASE = ''`（走同源），部署后配 rewrites 即可。

---

## 0.5 GET / 与 GET /api/info

`GET /` 现在返回一个**临时前端页面**（`web/index.html`，单文件、零依赖，读同源 `/api`）。
正式前端上线后整体替换这个文件即可。

`GET /api/info` 返回接口自述（机读）：

```json
{
  "service": "AI Industry Intelligence Radar",
  "version": "0.1.0",
  "description": "事件级 AI 热点：同一件事的多家报道合并成一张卡片，标出各家说法不一致的地方。",
  "endpoints": ["GET /api/events?...", "GET /api/events/{id}", "..."],
  "docs": "/docs"
}
```

`/docs` 是 FastAPI 自动生成的交互式文档，可以在页面上直接点着试接口。

---

## 1. GET /api/events

事件列表。分页 + 筛选 + 排序。

### 参数

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `q` | string | `""` | 关键词。匹配标题、摘要、线索名，**以及成员的抽取结果**（主题 / 一句话事实 / 实体）——后者是为了让"机器人"也能命中标题写着 `Robotics` 的事件 |
| `window` | string | `7d` | `24h` / `3d` / `7d` / `30d` / `all` |
| `type` | string | `""` | 事件类型，如 `模型发布`（见第 6 节） |
| `sort` | string | `heat` | `heat`（综合热度）/ `time`（最新）/ `sources`（来源多） |
| `page` | int | `1` | 从 1 开始 |
| `page_size` | int | `20` | 1–50 |

### 返回

```json
{
  "count": 11,
  "page": 1,
  "page_size": 2,
  "total_pages": 6,
  "items": [
    {
      "id": 12,
      "title": "亚马逊发布开放权重模型 Amazon Ergo",
      "summary": "2026年12月1日，AWS 在 re:Invent 发布开放权重模型 Amazon Ergo，MoE 架构总参数 1.1 万亿、每 token 激活 550 亿，上下文 100 万 token；权重已在 Hugging Face 提供下载，Bedrock 定价为每百万输入 token 1 美元、输出 3 美元。",
      "heat": 23,
      "importance": 4,
      "source_count": 8,
      "official_source_count": 3,
      "disagreement_count": 4,
      "event_type": "模型发布",
      "thread_key": "amazon",
      "first_seen": "2026-12-01T17:45:05+00:00",
      "last_updated": "2026-12-08T21:05:36"
    }
  ]
}
```

`count` 是**筛选后的总数**，不是当前页条数。

---

## 2. GET /api/events/{id}

单张事件卡，含时间线、多源对照、分歧。

```json
{
  "id": 12,
  "title": "亚马逊发布开放权重模型 Amazon Ergo",
  "heat": 23,
  "summary": "2026年12月1日，AWS 在 re:Invent 发布……",
  "why_it_matters": "权重可下载，支持 SGLang/vLLM 自部署，也可在 Bedrock 按量调用……但许可证禁止模型即服务转售。",
  "importance": 4,
  "first_seen": "2026-12-01T17:45:05+00:00",
  "last_updated": "2026-12-08T21:05:36",
  "source_count": 8,
  "thread_key": "amazon",
  "event_type": "模型发布",
  "official_source_count": 3,
  "timeline": [
    {
      "ts": "2026-12-08",
      "text": "技术拆解文章披露 Ergo 的 64 层稀疏 MoE 结构、3:1 混合注意力……",
      "source": "leiphone.com",
      "url": "https://www.leiphone.com/category/ai/xwnutxlAVxbyZynd.html"
    }
  ],
  "disagreements": [
    {
      "claim": "Ergo 在 AI SWE 基准上是否超过 Kimi K3.1 Pro",
      "sides": [
        {
          "source": "aboutamazon.com",
          "quote": "On this held-out set, Ergo outperforms every open-weights model we tested...",
          "url": "https://www.aboutamazon.com/amazon-ergo"
        },
        {
          "source": "cloud.tencent.com",
          "quote": "在 AI SWE 基准测试中，Ergo 的完成率为 65.4%，超过 Kimi K3.1 Pro 的 58.6%……",
          "url": "https://cloud.tencent.com/developer/article/2800674"
        }
      ],
      "note": "官方称在留出集上超过所有被测开放权重模型，但未给出具体分数；第三方转述的完成率数字与对比对象口径不一。"
    }
  ],
  "sources": [
    {
      "site": "aboutamazon.com",
      "title": "Introducing Amazon Ergo: A fast, cost-effective open-weights model",
      "url": "https://www.aboutamazon.com/amazon-ergo",
      "published_at": "2026-12-01T17:45:05+00:00",
      "key_claim": "亚马逊发布开源权重智能体推理模型Ergo，主打快速低成本。"
    }
  ],
  "generated_at": "2026-12-09T04:32:45+00:00"
}
```

**注意**：详情里**没有** `disagreement_count`，需要数量时用 `disagreements.length`。

---

## 3. GET /api/threads/{thread_key}

某个主体（公司/项目）最近的事件序列。`thread_key` 从列表或详情里取。

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `days` | int | `30` | 1–365 |

```json
{
  "thread_key": "google",
  "matched_keys": ["谷歌", "google", "谷歌 deepmind", "google deepmind", "deepmind"],
  "count": 2,
  "items": [
    {
      "id": 5,
      "title": "谷歌为MaxText加入四种上下文并行策略",
      "summary": "谷歌在开源JAX训练框架MaxText中集成四种上下文并行策略……",
      "source_count": 3,
      "last_updated": "2026-12-07T05:00:00+00:00"
    }
  ]
}
```

`matched_keys` 是中英文别名的展开结果，前端可以展示成"同时匹配了 5 种写法"，也可以忽略。

---

## 4. GET /api/sources

数据源清单与体量，用于"关于数据"页面。

```json
{
  "count": 12,
  "items": [
    {
      "source": "hn",
      "items": 412,
      "unique_urls": 412,
      "last_fetched_at": "2026-12-09T04:12:05+00:00",
      "is_manual": false
    }
  ]
}
```

`is_manual: true` 表示不是自动采集（`backfill` 是补源、`history` 是历史回填），前端可以过滤掉。

---

## 5. GET /api/stats

总览与"数据更新于"。

```json
{
  "items": 986,
  "events": 11,
  "unique_urls": 974,
  "sites": 36,
  "disagreements": 28,
  "data_updated_at": "2026-12-08T21:05:36",
  "generated_at": "2026-12-09T04:32:41+00:00"
}
```

`sites` 是**进入事件卡的来源站点数**（按域名去重），不是全库域名数。

---

## 6. 字段语义

### heat（排序用，展示可选）

```
heat = source_count × 2 + min(official_source_count, 2) × 2 + min(disagreement_count, 3)
```

为什么不用 `importance` 排序：`importance` 由每张卡独立打分，看不到其他事件，天然没有相对高低（实测 11 个事件全落在 4）。`heat` 由三个可核实的量合成，能真正区分。

**`importance` 是内部字段，不建议在 UI 上展示。** 需要展示"分量"时，用 `source_count` / `official_source_count` / `disagreement_count` 这三个标签。

### source_count / official_source_count

按**域名**去重。同一家媒体发三篇算一家。`official_source_count` 统计官方站点（如 `aboutamazon.com`、`blog.google`、`openai.com`）的数量。

### event_type 取值

`模型发布` `产品上线` `研究论文` `政策监管` `融资并购` `人事变动` `观点评论` `其他`
取事件内成员的高频值，可能为空字符串（未识别）。

### timeline 顺序

**最近在前**（`ts` 降序）。已入库的旧卡片也在读取时统一排序，前端不需要再排。

### disagreements

- `sides[].quote` 是**逐字校验过的原文**，来自来源页正文
- `quote` 为空字符串表示该来源**没提这件事**，展示成"未说明"，不要当缺失数据丢掉
- `note` 可能是 `null`

---

## 7. 错误

统一格式：

```json
{"detail": "事件 999 不存在"}
```

| 状态码 | 场景 | 返回体 |
|---|---|---|
| 422 | 参数校验失败（如 `page_size > 50`、`page < 1`） | `{"detail": [{"loc": [...], "msg": "..."}]}` |
| 404 | 事件 / 线索不存在 | `{"detail": "事件 9999 不存在"}` |
| 503 | 数据库未就绪 | `{"detail": "事件库未就绪：找不到数据库文件"}` |

参数校验由框架完成，返回 422 而不是 400，前端按 `response.ok` 判断即可，不要只认 400。

---

## 8. 缓存

除详情外，响应都带 `Cache-Control: public, max-age=300`（列表）或 `600`（统计/源）。
数据每天更新一次，缓存五分钟不会看到旧数据。

---

## 9. 前端接入

### 跨域

生产建议用 Next.js rewrites 走同源，不用配 CORS：

```js
// next.config.js
async rewrites() {
  return [{ source: '/api/:path*', destination: 'https://radar.gchcanliuweb.xyz/api/:path*' }]
}
```

开发期若直连 `127.0.0.1:8756`，后端已允许 `localhost:3000`。

### 开发期不依赖后端

`docs/sample_events.json` 是 11 张卡的**完整详情数组**，字段与 `GET /api/events/{id}` **逐字段一致**（已用脚本比对过）。可以直接 `import` 它写页面，等接口上线再换成 `fetch`。

**这是 2026-12-09 的快照**，不会自动更新；生产数据以接口为准。

```ts
// 列表项 = 详情去掉 timeline/sources/disagreements/why_it_matters，加上 disagreement_count
const toListItem = (d: EventDetail): EventListItem => ({
  ...d,
  disagreement_count: d.disagreements.length,
})
```

### TypeScript 类型

```ts
export type EventType =
  | '模型发布' | '产品上线' | '研究论文' | '政策监管'
  | '融资并购' | '人事变动' | '观点评论' | '其他' | ''

export interface EventListItem {
  id: number
  title: string
  summary: string
  heat: number
  importance: number
  source_count: number
  official_source_count: number
  disagreement_count: number
  event_type: EventType
  thread_key: string
  first_seen: string
  last_updated: string
}

export interface EventListResponse {
  count: number
  page: number
  page_size: number
  total_pages: number
  items: EventListItem[]
}

export interface TimelineNode { ts: string; text: string; source: string; url: string }
export interface DisagreementSide { source: string; quote: string; url: string }
export interface Disagreement { claim: string; sides: DisagreementSide[]; note: string | null }
export interface SourceItem {
  site: string
  title: string
  url: string
  published_at: string | null
  key_claim: string
}

export interface EventDetail extends Omit<EventListItem, 'disagreement_count'> {
  why_it_matters: string
  timeline: TimelineNode[]
  disagreements: Disagreement[]
  sources: SourceItem[]
  generated_at: string
}
```

---

## 10. 本期不做

| 不做 | 原因 |
|---|---|
| 写入接口 | 数据由后端管线生成，前端只读 |
| 用户系统 / 收藏 | 一期是公开只读，加登录会把部署复杂度放大一倍 |
| 全文搜索排序 | 现在的 `q` 是子串匹配，没有相关性排序 |
| 游标分页 | 事件量在几百以内，页码分页够用 |
