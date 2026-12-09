# AI Industry Intelligence Radar 事件级 AI 热点监控雷达

一款面向 AI 工程师的每日事件监控与差异分析。  
主要功能为同一事件的多篇报道整合，标出来源之间说法差异，每天更新，方便判断消息是否可信。

[![GitHub](https://img.shields.io/badge/GitHub-Residualcanliu%2FAI--Industry--Intelligence--Radar-2a5596?logo=github&logoColor=white)](https://github.com/Residualcanliu/AI-Industry-Intelligence-Radar)
[![License](https://img.shields.io/badge/license-MIT-3d8f4e)](./LICENSE)
[![在线](https://img.shields.io/badge/在线-radar.gchcanliuweb.xyz-2a5596)](https://radar.gchcanliuweb.xyz)
[![Python](https://img.shields.io/badge/python-3.12-3572a5?logo=python&logoColor=white)](https://www.python.org/)
[![数据源](https://img.shields.io/badge/数据源-11%20个-b5651d)](#数据源)

> [!NOTE]
> 每日 12:30 爬取更新，当前收录 1,000+ 条原始资讯、11 个事件、36 个来源站点。
> 接口只读，MCP 需要单独申请 token（见 [MCP 接入](#mcp-接入)）。

## 目录

- [介绍](#介绍)
- [在线体验](#在线体验)
- [怎么工作](#工作流)
- [快速开始](#快速开始)
  - [HTTP API](#http-api)
  - [MCP 接入](#mcp-接入)
  - [Skill 安装](#skill-安装)
- [本地部署](#本地部署)
- [代码结构](#代码结构)
- [数据源](#数据源)
- [成本](#成本)
- [已知限制](#已知限制)
- [开发](#开发)
- [开源协议](#开源协议)
## 介绍
本项目将十几个公开 AI 资讯源增量抓取资讯，按事件**聚合**多家报道，逐条比对各家数字与表述，通过**向量召回 + 模型判定**将不一致处单独列出并附原句和链接，每日更新，帮助 AI 工程师快速核对一件事的多方说法。  

在 AI 类资讯中，转述链通常很长且存在多样化差异，例如**第三手报道把“官方称”改成了“实测”**，模糊**基准测试还是现场演示**等。当前大部分现成的聚合工具只做聚合，不做核对。使得需求人员需花费大量时间审查。下面为爬取案例：

Ergo 模型发布时：  
- **亚马逊官方博客**："在留出集上超过所有被测开放权重模型"，**没给分数**；
- **腾讯云**：AI SWE 完成率 65.4%，超过 Kimi K3.1 Pro 的 58.6%，但低于 Claude Opus 5.5 的 85.3%；
- **百家号**：重复"超过了 Kimi"内容。

三家说的方向一致，颗粒度却不同。本项目会通过**向量召回加模型判定**判断同一事件，并**逐条抽取数字与限定条件**后比对报道之间的不一致并展示



## 在线体验

| 入口 | 地址 | 说明 |
|---|---|---|
| 网页 | [radar.gchcanliuweb.xyz](https://radar.gchcanliuweb.xyz) | 自己写的临时页面，正式前端在开发中 |
| HTTP API | `https://radar.gchcanliuweb.xyz/api/events` | 只读 JSON，字段说明见 [`docs/api-contract.md`](docs/api-contract.md) |
| MCP | `https://radar.gchcanliuweb.xyz/mcp` | 给 Claude 等客户端用，需要 token |

演示版网页列表按综合热度排序，点标题展开时间线与分歧，支持关键词搜索与 24 小时 / 7 天 / 30 天切换。



## 工作流

| 步骤 | 主要流程 | 关键约束 |
|---|---|---|
| 采集 | 11 个源的 RSS / API | 同域限流，跨源同 URL 标 `dup` 而不重复入库 |
| 抽取 | 每条资讯出一句话事实、实体、重要度 | 结构化输出，字段级校验 |
| 向量化 | 1024 维， Cloudflare  | 缺向量的条目会让归并静默失效，因此单独成步 |
| 归并 | 判断种子是否属于已有事件 | 先向量召回，再让模型三档判定 |
| 补源 | 用搜索 API 补找其他报道 | 建事件前先查一次归并，挡住"同批重复建卡" |
| 成卡 | 生成事件卡与分歧 | 分歧引文来自正文，逐字校验 |
| 体检 | 21 项结构检查 | 有 FAIL 就非零退出，让定时任务能感知 |

**细节补充：**  
- 事件聚类：采用向量召回 + 三档判定，而非标题相似度，因为不同媒体对同一件事的**标题切入点**差异很大，~~有标题党~~
- 分歧表达：引文逐字取自正文，禁止改写，主要**防止**混入模型总结的口吻，削弱来源归因
- 一手信源：建事件后做 site: 定向补搜，原因是通用搜索结果靠前位置常被媒体报道占据，官方博客或一手公告容易被挤出前列


## 快速开始

### HTTP API

路由，无写入、鉴权，数据均为公开资讯

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/events` | 列表，支持 `q` / `window` / `type` / `sort` / `page` / `page_size` |
| GET | `/api/events/{id}` | 单张事件卡，含时间线、多源、分歧 |
| GET | `/api/threads/{thread_key}` | 某主体最近的事件序列 |
| GET | `/api/sources` | 数据源清单与体量 |
| GET | `/api/stats` | 总览与数据更新时间 |

字段语义、错误码、TypeScript 类型在 [`docs/api-contract.md`](docs/api-contract.md)。仓库里还有一份 [`docs/sample_events.json`](docs/sample_events.json)，与详情接口逐字段一致

### MCP 接入

MCP 走 Streamable HTTP，**需要 token**。

> **申请方式**：发邮件到 **gaochaohongmail@foxmail.com**，说明用途即可，一般当天回复。token 仅用于访问只读数据，不会向你索取任何账号信息。

拿到 token 后，把下面这段提示词给到 AI 客户端：

```
请帮我接入一个远程 MCP 服务：
名称：ai-radar
传输方式：streamable-http
地址：https://radar.gchcanliuweb.xyz/mcp
请求头：Authorization: Bearer <在这里填你的 token>
接好之后，用 search_events 查一下最近 7 天的事件，确认能返回数据。
```

命令行客户端也可以一行配好：

```bash
claude mcp add --transport http ai-radar https://radar.gchcanliuweb.xyz/mcp \
  --header "Authorization: Bearer <你的 token>"
```



| 工具 | 用途 | 返回开销 |
|---|---|---|
| `search_events(query, window, limit)` | 按关键词与时间窗检索 | 每条约 100 token |
| `get_event(event_id)` | 一张完整事件卡 | 约 800 token |
| `get_thread(thread_key, days)` | 某主体的最近事件序列 | 约 100 token / 条 |

建议先 `search_events` 看列表，只对重要度高的调 `get_event`——一次把十个事件全展开会**白烧几千 token。**

细节与排错见 [`docs/mcp-remote.md`](docs/mcp-remote.md)。

### Skill 安装

[`skills/ai-event-digest/SKILL.md`](skills/ai-event-digest/SKILL.md)用于规定的是"怎么用这三个工具写简报"，主要包括先搜再取详情、只引真实链接、分歧引原句、查不到不许反推等

安装提示词：

```
请安装一个名为 ai-event-digest 的技能：
从 https://raw.githubusercontent.com/Residualcanliu/AI-Industry-Intelligence-Radar/main/skills/ai-event-digest/SKILL.md
下载 SKILL.md，放到你的 skills 目录下的 ai-event-digest/ 子目录里，
放好后告诉我它能否被识别。这个技能依赖 ai-radar 这个 MCP 服务。
```

装好之后问"今天 AI 圈有什么值得看的"，它会按技能里定的规矩取数与组织内容。


## 本地部署

### 本页面适用于考虑将项目核心功能部署本地的用户

Python版本要求： 3.12。

```bash
git clone https://github.com/Residualcanliu/AI-Industry-Intelligence-Radar.git
cd AI-Industry-Intelligence-Radar
python3.12 -m venv .venv
./.venv/bin/pip install -r requirements-api.txt
```

配置文件放在根目录 `.env`：

```ini
DEEPSEEK_API_KEY=sk-xxx          # 必需，抽取与成卡
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash

CLOUDFLARE_ACCOUNT_ID=xxx         # 向量化，免费额度
CLOUDFLARE_API_TOKEN=xxx

BAIDU_API_KEY=bce-v3/xxx          # 补源搜索，每天 50 次免费
BAIDU_BASE=https://qianfan.baidubce.com/v2
TAVILY_API_KEY=tvly-xxx           # 历史回填，每月 1000 次免费

MCP_TOKEN=xxx                     # 远程 MCP 的访问令牌
```

初始化并跑一次：

```bash
./.venv/bin/python -c "from app import db; db.init_db()"
./.venv/bin/python scripts/collect.py      # 采集
./.venv/bin/python scripts/extract.py      # 抽取
./.venv/bin/python scripts/embed_all.py    # 向量化
./.venv/bin/python scripts/merge_events.py --apply
./.venv/bin/python scripts/backfill.py --seeds 10
./.venv/bin/python scripts/build_cards.py --missing
./.venv/bin/python scripts/health.py       # 体检
```

也可以一条命令跑完七步：

```bash
./.venv/bin/python scripts/daily.py
```

起本地服务：

```bash
./.venv/bin/python -m uvicorn app.api:app --host 127.0.0.1 --port 8756
```

### 成本
本项目采用DeepSeek，跑批时间安排在 12:30（谷价），日常跑批一次约 ¥0.2–0.7，取决于新条目数量

| 环节 | 单价 | 说明 |
|---|---|---|
| 抽取 | ¥0.0007–0.0034 / 条 | 占大头，随正文长度浮动；低相关度的会被挡掉，不付卡片的钱 |
| 成卡 | ¥0.008 / 事件 | 只在事件有变动时重建 |
| 归并判定 | ¥0.0009 / 次 | |
| 补源搜索 | ¥0 | 百度每天 50 次免费，回填走 Tavily 每月 1000 次 |
| 向量化 | ¥0 | Cloudflare 免费额度 |




## 代码结构

```
app/
  sources/          源适配器，11 个源 2 种实现（feed / HN API）
  search/           搜索服务抽象：baidu / tavily / deepseek 三实现
  config.py         环境变量与常量（UA、IPv4 策略、数据库路径）
  db.py             SQLite 连接与 schema
  schema.sql        表结构
  fetcher.py        同域限流、指数退避、浏览器 UA
  extract.py        trafilatura 正文抽取
  prompts.py        三个提示词与五个校验模型
  llm.py            DeepSeek 调用封装（结构化输出、成本记账）
  ledger.py         每次调用的成本账本
  normalize.py      URL 归一化、SimHash
  threads.py        主体别名归一（谷歌 / Google / DeepMind）
  merge.py          事件归并：向量召回 + 三档判定
  backfill.py       补源建事件
  official.py       官方源定向补找
  cards.py          事件卡生成
  queries.py        查询层，HTTP 与 MCP 共用
  api.py            FastAPI 五个路由
mcp_server/
  server.py         三个工具的定义
  http.py           远程入口（Streamable HTTP + Bearer 鉴权）
  run.py            stdio 入口（本机开发用）
scripts/
  daily.py          七步管线
  health.py         21 项链路体检
  backfill_history.py  用搜索 API 回填历史
  probe_candidates.py  新源可达性探测
docs/
  api-contract.md   接口协议
  mcp-remote.md     MCP 远程接入
  spider.md         全部源与抓取方式
  sample_events.json  与接口同形的样例数据
skills/
  ai-event-digest/SKILL.md  简报技能
deploy/
  radar-api.service / radar-mcp.service / radar-daily.timer / vps-setup.sh
web/
  index.html        线上临时页面，单文件零依赖
```

## 数据源

采用 RSS 或公开 API

| 类别 | 源 |
|---|---|
| 官方 | OpenAI Blog、Google Blog（AI）、Microsoft Research、NVIDIA Blog、Hugging Face（镜像） |
| 中文媒体 | 量子位、InfoQ 中文、Solidot |
| 英文社区 | Hacker News、Lobsters |
| 学术 | arXiv（只留有代码或会议标注的） |

另外两条非 feed 通道：`backfill` 用搜索 API 给事件补找其他报道，`history` 用来回填过去几天的内容——RSS 只提取最近 20 条

暂时无法爬取源：知乎专栏 (403)、V2EX (机房不可达)、Reddit 与 RSSHub (不通)、掘金机房 (无条目)，已标记在 [`docs/spider.md`](docs/spider.md)


## 已知限制

**事件覆盖偏向能抓到的站点。** 知乎、Reddit 这类工程师聚集地抓不到，事件里的来源就系统性偏向 CSDN、云厂商文档站、少数几家媒体。这对"面向 AI 工程师"的定位是个偏差，改的方向是换源而不是修抓取。

**重要度没有区分度。** 每张卡独立打分，看不到其他事件，结果 11 个事件全落在 4 分。所以排序改用合成热度（来源数×2 + 官方源×2 + 分歧数），重要度只作为内部字段。

**正文抓取成功率约六成。** 实测 22 个搜索结果的 URL，59% 能拿到正文，其余是站点拒绝、网络不通、JS 空壳。抓不到的条目直接跳过，不会产生错数据，只是数量少。

**单机单库，没有备份。** 数据在 VPS 的一块云盘上，挂了就没了。

**MCP 是单 token，没有按用户区分，也没有限流。**

## 开发

```bash
./.venv/bin/python -m unittest discover -s tests   # 19 个单测
./.venv/bin/python scripts/health.py               # 链路体检
./.venv/bin/python -m ruff check .                 # 风格检查
```

体检覆盖九段工序、21 项检查，每项都给出可核实的数字与期望值，用于检查结构完整性。  
内容质量不在检查范围内，例如摘要是否忠实原文、打分是否准确，需要人工抽检。

加新源前的两个探测脚本：

```bash
./.venv/bin/python scripts/probe_candidates.py   # 可达性
./.venv/bin/python scripts/probe_community.py    # 社区类源
```


## 开源协议

[MIT](./LICENSE)。

数据版权归各原始站点所有，本项目只做聚合与比对，不存储全文、不转载正文。引用时请回到原文链接。
