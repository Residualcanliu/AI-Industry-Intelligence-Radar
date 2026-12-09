# 爬取源清单

记录当前启用的每一个源、抓取方式、参数与限制，以及**试过但不可用的源**（附证据）。
新增源前先看最后一节"怎么验证"，别凭感觉加。

最后更新：2026-12-09

## 一、启用的源（11 个）

### 结构化 feed / API 类

| 源 | 地址 | 方式 | 单次上限 | 需抓正文 | 过滤规则 | 备注 |
|---|---|---|---|---|---|---|
| `hn` | `hacker-news.firebaseio.com/v0/` | Firebase JSON API | 120 | 否 | 无 | 英文技术社区，工程师聚集，热度信号强 |
| `arxiv` | `export.arxiv.org/api/query` | Atom feed | 200 | 否 | `arxiv_acceptable`：只留有代码或会议标注的 | 日均 300–500 篇，全收会退化成论文列表 |
| `qbitai` | `qbitai.com/feed` | RSS 2.0 | 60 | **是** | 无 | 中文 AI 主力源，feed 只有摘要 |
| `infoq` | `infoq.cn/feed` | RSS 2.0 | 60 | **是** | 无 | 工程视角；时间戳需校正（源站给的是抓取时间） |
| `solidot` | `solidot.org/index.rss` | RSS 2.0 | 60 | **是** | 无 | 科技边界补充 |
| `hf_mirror` | `hf-mirror.com/blog/feed.xml` | RSS（镜像） | 50 | 否 | 时间窗裁剪 | 官方域名在国内不可达，走镜像；feed 是全量历史 |
| `openai` | `openai.com/blog/rss.xml` | RSS 2.0 | 50 | 否 | 无 | 官方一手口径 |
| `gblog_ai` | `blog.google/technology/ai/rss/` | RSS 2.0 | 40 | 否 | 无 | 谷歌 AI 官方；`deepmind.google` 直连被 TLS 阻断，靠这个覆盖 |
| `msr` | `microsoft.com/en-us/research/feed/` | RSS 2.0 | 30 | 否 | 无 | 研究到工程的桥，更新慢（周级） |
| `nvidia` | `blogs.nvidia.com/feed/` | RSS 2.0 | 40 | 否 | 无 | 硬件与推理栈的一手信息 |
| `lobsters` | `lobste.rs/rss` | RSS 2.0 | 30 | **是** | 无 | 技术社区，与 HN 互补，跨源重复率约 40%（自动去重） |

### 非 feed 的输入通道

| 通道 | 方式 | 说明 |
|---|---|---|
| `backfill` | 搜索 API 定向检索 | 事件建立后补找其他报道，按"主体 + 主题"拼查询词。这是"几家来源"的来源 |
| `history` | 搜索 API 历史回填 | 突破 RSS 只给最近 20 条的限制，按主题词检索过去 N 天 |

`backfill` / `history` 不是爬虫，走的是搜索服务（见第三节）。

## 二、抓取链路

```
源适配器（sources/）
   ↓  只负责拿到"标题 + 链接 + 摘要"
Fetcher（fetcher.py）
   ↓  同域限流（并发 + 最小间隔）、429/5xx 指数退避、最多 3 次
正文抽取（extract.py）
   ↓  trafilatura 本地解析，免费
付费兜底（deepseek fetch）
   ↓  仅当本地抽出 < 200 字才调用，¥0.005/次
入库（raw_item）
```

### 两个必须做对的地方

**限流不是"跑得慢"，是避免被封。** 每个域独立信号量，最小间隔随机化。

**UA 用浏览器串。** 带 `bot/compatible` 和自家网址的 UA 会被部分 CDN 直接判为机器人。当前配置：

```
Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ... Chrome/131.0.0.0
```

**强制 IPv4。** 阿里云机房常无 IPv6，部分站点（V2EX 等）的 AAAA 记录会先被尝试，报 `Network is unreachable`，看起来像被墙。`local_address="0.0.0.0"` 把 socket 锁死 IPv4。

## 三、搜索服务（补源与回填用）

| 服务 | 端点 | 免费额度 | 特点 | 用途 |
|---|---|---|---|---|
| 百度千帆 | `POST /v2/ai_search` | 50 次/天 | 中文强，返回精确到秒的 `date`；英文时效差 | 日常补源（默认） |
| Tavily | `POST /search` | 1000 次/月 | 英文强，中文偏少；全带发布时间 | 批量回填 |
| DeepSeek | 内置 search | 按次 ¥0.005 | 中英文均衡，最快 | 两者都失败时兜底 |

三家结果的 URL 重合度实测 **0%**——索引池完全不同，可以叠加用，不是替代关系。

## 四、试过但不可用的源

**这些不要再试。** 每条都附了证据，环境是阿里云国内机房。

| 目标 | 尝试方式 | 结果 | 判断 |
|---|---|---|---|
| `zhuanlan.zhihu.com` | HTML | HTTP 403；换 Chrome UA、加 Referer 均 403；DeepSeek 兜底也 0 字 | IP/JS 挑战级反爬，放弃 |
| `www.v2ex.com` | RSS `index.xml` | `curl -4` 10 秒超时，`curl -6` 秒失败，httpx 报 `ENETUNREACH` | 机房 IP 被挡，放弃 |
| `reddit.com` | JSON API + RSS | `ENETUNREACH` / `Connection reset` | 不可达，放弃 |
| `rsshub.app` | 知乎热榜 / 日报 | `ENETUNREACH` | 不可达，放弃 |
| `juejin.cn` | RSS | **本地 20 条正常；机房 200 但 2397 字节反爬页、0 条目** | IP 级拦截，已从源列表移除 |
| `docs.cloud.google.com` | HTML | 20s 超时 | 不可达 |
| `www.jiqizhixin.com` | 猜的 `/rss`、`/feed` | 返回 3251 字节非 feed | 无公开 feed |
| `infix.ai` | 搜索 `site:` | 0 结果 | 小站未被索引 |
| `mistral.ai/news` | HTML | 502 | 线路问题，可再试 |
| `ai.meta.com/blog/rss/` | RSS | SSL EOF | 可再试，优先换 `about.fb.com` |

### 一个判断

社区类源（V2EX / Reddit / RSSHub / 掘金）在国内机房**普遍不可达**，这不是"某个源的问题"。

继续找替代品会陷入"试一个、失败、再试一个"的循环。缺的中文实操内容，靠搜索 API 定向回填更现实——百度能搜到那些站的帖子内容，不需要直连。

## 五、抓取失败的真实分布

2026-12-09 实测，22 个搜索结果的 URL：

| 结论 | 占比 | 典型站点 |
|---|---|---|
| 成功 | 59% | cloud.baidu.com、csdn.net、eet-china.com |
| 站点拒绝（403/404） | 18% | 知乎 |
| 网络不通 | 14% | reddit、docs.cloud.google |
| JS 空壳（200 但 0 字） | 9% | oschina、fdeaihub |

**"抽取算法不行"只占 9%。** 其余是站点与网络层面的拒绝——不该去改抽取逻辑，而该按域名放弃或换源。

已知抓不到的域名在 `app/sites.py` 的 `UNFETCHABLE` 里，命中后直接跳过，**不调付费兜底**（兜底对它们同样无效，测过）。

## 六、怎么验证一个新源

**不要凭感觉加。** 三步：

```bash
# 1. 探可达性（是否 feed、有多少条、最新时间）
python scripts/probe_candidates.py

# 2. 社区类源单独探（会走真实链路：浏览器 UA + IPv4）
python scripts/probe_community.py

# 3. 加了之后跑一次采集，看这个源实际入库多少
python scripts/collect.py
```

**关键：验证必须在目标环境做。** 本地带代理、机房直连，结果可能完全相反——掘金就是本地通、机房不通。

## 七、怎么加一个新源

RSS 类只要在 `app/sources/__init__.py` 的 `build_adapters()` 里加一行：

```python
FeedAdapter(
    "源名",                  # 存进 raw_item.source
    "https://.../feed",      # feed 地址
    needs_body=True,         # feed 只有摘要时为 True
    post_filter=xxx,         # 可选：进库前的过滤函数
    max_items=40,
    note="为什么加它",
)
```

不需要动管线代码——这是 `SourceAdapter` 契约的价值。

**注意事项**：

- `needs_body=True` 意味着每条都要抓一次正文，会触发限流，日增量大的源要慎用
- 综合站（如掘金）要加 `post_filter` 先筛关键词，否则噪音会全额过一遍抽取（¥0.0016/条）
- 加完记得在体检里看"7 天无新增的源"这一项，单源静默失效最难发现
