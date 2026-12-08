# D1 数据源探测报告

> 执行时间：2026-12-07 12:30–12:45（GMT+8）
> 脚本：`scripts/probe_sources.py`
> 原始输出：`data/probe/report.json`、`data/probe/*.sample.json`

---

## 0. 结论速览

| 判断 | 内容 |
|---|---|
| 可做 | 7 个源全部可达，其中 3 个中英文 RSS、1 个 JSON API、1 个 Atom API、1 个镜像 RSS、1 个官方博客 |
| 原计划要改 | Reddit 与 huggingface.co 在本机网络**完全不可达**，必须替换；GitHub Trending 网页超时 |
| 建表前必须先解决 | 5 个问题，见第 3 节。其中"正文不在 feed 里"和"InfoQ 时间戳偏移 8 小时"会直接影响数据模型 |

原方案（照参考图）列的是 Bing、HackerNews、B站、Twitter。实测下来 **B 站与 Twitter 在无登录、无反爬对抗的前提下不可行**，HackerNews 可行但要走 Firebase API 而非网页。方案已按实测结果重排。

---

## 1. 可达性实测

| 源 | 类型 | 状态 | 延迟 | 体积 | 条目 | 备注 |
|---|---|---|---|---|---|---|
| Hacker News | JSON API | OK | 3075ms | 6.0KB | 5 | `newstories` 返回 ID 列表，需逐条二次请求 |
| arXiv | Atom API | OK | 893ms | 13.7KB | 5 | 官方要求请求间隔 ≥3s |
| 量子位 | RSS | OK | 176ms | 6.4KB | 10 | 中文 AI 主力源 |
| InfoQ 中文 | RSS | OK | 240ms | 13.8KB | 20 | 偏工程，事件密度低 |
| Solidot | RSS | OK | 292ms | 20.5KB | 19 | 科技新闻，边界补充 |
| HuggingFace Blog | RSS（镜像） | OK | 1965ms | 272KB | 928 | 全量历史，需时间窗裁剪 |
| OpenAI Blog | RSS | OK | 497ms | 881KB | 1447 | 全量历史，2015 年起 |

### 不可达清单（已排除，不再尝试）

| 目标 | 错误 | 替代方案 |
|---|---|---|
| `reddit.com` | 502 ProxyError（JSON/RSS 均失败） | 换量子位 + InfoQ 承担"多源"角色 |
| `huggingface.co` | 502 ProxyError | `hf-mirror.com` 镜像，实测可用 |
| `news.ycombinator.com` | 502 ProxyError | 走 `hacker-news.firebaseio.com` API |
| `github.com/trending` | ReadTimeout | 改用 DeepSeek Search API（`site:github.com/trending`）或 Fetch |

> 这张表本身是资产：README 里写明"为什么某些源被排除"，比声称"支持 8 个源"更可信。

---

## 2. 每源字段与游标策略

### Hacker News（JSON API）
```
字段：by, descendants, id, score, text, time, title, type, url
游标：id 单调递增（当前 50791103）。用 max(id) 记录水位，或用 newstories 列表取前 N
时间：time 为 Unix 秒，可直接转 UTC
坑：无正文。外链文章需另外抓取；纯文本帖才有 text 字段
```
**策略**：`cursor = max(id)`，每次取 `id > last_id and id <= maxitem` 的区间，并发 5 请求。`score` 与 `descendants` 可直接作为重要性先验。

### arXiv（Atom）
```
字段：author, category, comment, id, link, primary_category, published, summary, title, updated
游标：published 倒序（当前最新 2612.07530v1）
正文：summary 即摘要，平均 1756 字符，够做 L2 抽取，不必抓 PDF
坑：updated 会因论文改版而变动，且与 published 可能不同；id 带版本号 v1/v2
```
**策略**：游标用 `published` 下界；去重键用去掉版本号的 arxiv id（`2612.07530`），否则同一论文改版会被当成新条目。

### 量子位 / InfoQ / Solidot / HF / OpenAI（RSS）
```
字段：guid, link, title, pubDate, description, category/creator
游标：pubDate 倒序
正文：description 基本为空或只有一句"点击查看原文"——见 3.1
```

---

## 3. 建表前必须解决的五个问题

### P1 正文不在 feed 里，必须二次抓取
实测 RSS 的 `description` 长度：量子位 14 字、InfoQ 7 字、Solidot 366 字。**拿不到正文，L2 抽取和事件聚类都会退化成"只靠标题"**。

抓取可行性已验证：

| 站点 | 页面体积 | `trafilatura` 抽取正文 |
|---|---|---|
| 量子位 | 50KB | 1755 字 |
| InfoQ | 342KB | 6562 字 |
| Solidot | 15KB | 524 字 |

**决策**：引入 `trafilatura` 做正文抽取（纯 Python，基于 lxml），失败时降级为"标题 + RSS 摘要"入 `content` 字段并标记 `content_quality='title_only'`。抽取失败率会进成本面板。

### P2 InfoQ 时间戳整体偏移 8 小时
探测时刻 UTC `04:32`，而 InfoQ 最新条目 pubDate 为 `12:32 GMT`——**未来 8 小时**。说明它把北京时间误标为 GMT。

**决策**：入库前加时间合理性校验，规则如下，命中即校正并记 `ts_fixed=1`：

```
if published_at > now + 2h:  published_at -= 8h
if published_at < now - 400d: reject（防止镜像 feed 的 2020 年数据混入）
```

这条规则必须写进数据模型而不是散落在代码里，否则后面无法统计"多少条被校正"。

### P3 全量 feed 首次灌入会带进历史数据
HF 镜像 928 条（2020-02 起）、OpenAI 1447 条（2015-12 起）。

**决策**：首灌按 `FIRST_RUN_WINDOW_DAYS=7` 裁剪，只收 `published_at > now - 7d` 的条目。否则首日就会产生上千次 LLM 调用，成本面板第一天就爆。

### P4 RSS 窗口是滚动的，不能"只取最新 N 条"
两次运行间隔 14 分钟，量子位返回的条目集合已发生变化（时间跨度从 `12-05 09:05 ~ 12-07 03:48` 变为 `12-05 05:13 ~ 12-06 04:13`），说明 feed 长度与排序会抖动。

**决策**：不按"前 N 条"截断，而是**全量解析后按 pubDate 水位过滤**——只入库 `published_at > 该源 last_seen_at` 的条目，并且 `last_seen_at` 只在成功入库后推进。这样即使 feed 抖动也不会漏。

### P5 HN 是 N+1 请求，必须控并发
5 条数据产生 6 次请求、3 秒延迟。若日增 500 条，就是 500 次串行请求。

**决策**：并发 5 + 单域令牌桶（1 req/100ms），并优先用 `newstories` 前 100 而非全区间扫描。

### P6 URL 规范化有实证样本
InfoQ 的 link 形如 `https://www.infoq.cn/article/YEuOLUXkGDBjuqGyuhRE?utm_source=rss&utm_medium=article`，同一个 URL 在 feed 里带追踪参数、在页面里不带。

**决策**：规范化规则固定为——去 `utm_*`、`ref`、`source`、`spm`、`from`，去 fragment，统一小写 host，去结尾斜杠。这条规则要有单元测试，因为"重复率 <5%"这个简历指标直接依赖它。

---

## 4. 修订后的源清单

| 角色 | 源 | 类型 | 为什么选它 |
|---|---|---|---|
| 英文一手信号 | Hacker News | JSON API | 覆盖技术圈首发，score 可做重要性先验 |
| 学术信号 | arXiv (cs.AI/CL/LG) | Atom API | 结构化最好，摘要即正文 |
| 中文主力 | 量子位 | RSS + 正文抓取 | 中文 AI 事件密度最高，是"多源报道"的主要供给 |
| 中文质量源 | InfoQ 中文 | RSS + 正文抓取 | 工程视角，适合做"分歧检测"的另一方 |
| 边界补充 | Solidot | RSS | 补非 AI 话题，避免事件池过窄 |
| 厂商一手 | OpenAI Blog | RSS + 时间窗裁剪 | 官方口径，作为"权威源"锚点 |
| 模型生态 | HuggingFace Blog（镜像） | RSS + 时间窗裁剪 | 开源模型动态 |
| 长尾补源 | DeepSeek Search API | JSON API | ¥0.005/次，补中文长尾与 GitHub Trending |

从 4 源扩到 7 源 + 1 个搜索补源，但**每个新增源都有一句"为什么选它"**，这是简历里"多源聚合"能讲清楚的前提。

---

## 5. 依赖清单（D2 建 `requirements.txt`）

```
httpx==0.29.0          # 异步 HTTP
trafilatura            # 正文抽取（实测有效）
feedparser             # 可选：RSS 边界情况比手写解析更稳
pydantic               # 抽取结果校验
apscheduler            # 进程内定时
openai                 # OpenAI 兼容客户端，同时用于 DeepSeek 与 bge-m3
```
环境已就绪：Python 3.13.14 + `.venv`（httpx、trafilatura 已装）。

---

## 6. 对 PLAN.md 的修订

已完成回写，涉及三处：

1. **源清单**：Reddit → 量子位 / InfoQ / Solidot；HuggingFace 直连 → hf-mirror 镜像；GitHub Trending → Search API。
2. **采集层**：新增"正文二次抓取 + trafilatura 抽取"环节，`content_quality` 字段。
3. **时间戳**：新增合理性校验与 `ts_fixed` 标记。这一条同时是成本与可观测性的一部分。

---

## 7. D2 任务（已确认可执行）

1. 建 SQLite schema（`raw_item` / `extracted` / `event` / `llm_call`），包含 `content_quality`、`ts_fixed`、`simhash`。
2. 实现 `SourceAdapter` 抽象 + 4 个实现（HN、arXiv、量子位、InfoQ），先跑通不接 LLM。
3. 实现 URL 规范化 + 单元测试（用 InfoQ 的 utm 样本做用例）。
4. 实现正文抓取队列（并发 5、单域限流、trafilatura 抽取）。
5. 跑一次全量首灌（7 天窗口），输出"抓了多少条、去重多少、抽取成功率多少"三个数。
