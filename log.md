# 开发日志

> **规则：只追加，不修改历史条目。最新的写在最底部。**
>
> 这个文件只记三件事：今天做了什么、结果如何、下一步是什么。
> - 踩的坑、犯的错 → 看 [PITFALLS.md](PITFALLS.md)
> - AI 调用的时间 / 内容 / 回答 → 看 [AI_log.md](AI_log.md)
> - 方案与选型理由 → 看 [PLAN.md](PLAN.md)
>
> 阶段报告（探测、采集、评测等）另有完整文档，放在 `docs/` 下，这里只留一行索引。

---

## 2026-12-07 · 周一

### D1 · 数据源探测

**目标**：在动手建表之前，先确认哪些数据源在这个网络环境里真的能拿到数据。

**做了什么**：写 `scripts/probe_sources.py`，对 7 个候选源做可达性、字段、日期格式、条目量、延迟的探测，并把每个源的原始样本落盘。顺带验证了 3 篇正文页能不能抽出正文。

**结果**：7 个源全部可达。Reddit、huggingface.co、news.ycombinator.com、github.com/trending 四个源不可达（代理 502 或超时），已替换。

**结论**：
- 源清单从"4 源"重排为"7 源 + 1 个搜索补源"，每个源都有一句"为什么选它"
- 引入 `trafilatura` 做正文抽取（实测 1755 / 6562 / 524 字）
- InfoQ 的时间戳整体偏移 8 小时，必须入库前校正

**报告**：[docs/D1-probe-report.md](docs/D1-probe-report.md)

---

### 部署方案定稿

**做了什么**：评估了 Vercel、Cloudflare、Docker、自有 VPS 四条路。

**结论**：
- 用已有的阿里云 VPS（2 核 / 1.7G / 40G），`systemd` 托管 + Caddy 反代 `radar.gchcanliuweb.xyz`
- 不用 Docker（1.7G 内存下守护进程白占 100MB）
- 不用 Cloudflare（免费层跑不了 lxml，`trafilatura` 会失效）
- 不用 `cc.cd`（境外未备案域名，境内机器上不了 80/443）

**下一步**：D11 才动手，现在只确认可行。

---

### D2 · 采集管线

**目标**：建表 + 写适配器 + 跑一次首灌，拿到三个基线数字。

**做了什么**：
- 7 张表（`source_state` / `raw_item` / `extracted` / `event` / `event_item` / `annotation` / `llm_call`）
- `SourceAdapter` 协议 + 两个实现（`FeedAdapter` 覆盖 RSS/Atom 六源，`HNAdapter` 走 Firebase API）
- URL 规范化、SimHash 内容指纹、时间戳合理性校验，13 个单元测试
- 采集管线：拉取 → 规范化 → 去重 → 补正文 → 校验 → 入库 → 推进游标

**结果**：首灌 260 条入库，177 次请求，0 失败，约 20 秒。

**三个数字**：
- 首灌 177 次请求 → 日常增量 7 次请求（每源一次列表）
- 正文抽取成功率 49/49（qbitai / infoq / solidot 三源有正文的全成功，1 条失败）
- 时区校正 11 条（全部来自 InfoQ）

**遗留问题**：HN 有 116/120 是 `title_only`（外链正文不在站内），D3 用 `score` 做先验，只对高分条目补抓。

**报告**：[docs/D2-collect-report.md](docs/D2-collect-report.md)

---

### 日志体系与 AI 记账

**做了什么**：建立 `log.md` / `AI_log.md` / `PITFALLS.md` 三个文件并定好边界；实现 `app/ledger.py`，让后续每一次 LLM 调用同时落库（`llm_call` 表）和落盘（`AI_log.md`），并内置 DeepSeek 分时计费。

**为什么**：成本面板的地基必须在第一次 LLM 调用之前打好，事后补是补不回来的。

**下一步**：D3 接 `deepseek-flash` 做 L2 结构化抽取。

---

### D3 · 结构化抽取

**目标**：把 260 条原始条目变成结构化数据，并且第一次把 LLM 花费记进账。

**做了什么**：
- `.env` 存密钥（已在 `.gitignore` 里），`config.py` 自解析，不引入额外依赖
- `app/llm.py`：JSON Output 调用 + 记账 + 空响应检查
- `app/prompts.py`：抽取 schema 与提示词分离，便于以后 A/B 改 prompt
- `app/ledger.py` 接通真实调用，`AI_log.md` 第一次被代码写入
- `scripts/extract.py`：单条失败不中断整批，结果幂等写回

**结果**：367 条全部抽取成功，0 失败，**¥0.3575**，平均每条 **¥0.00097**（输入 525 / 输出 67 token）。

**三个发现**：
- `deepseek-flash` 默认开思考模式，思维链会吃掉 `max_tokens`，且开启时 `temperature` 不生效 → 显式关闭
- HN 抓 `newstories` 拿不到热度（中位 score=1），改 `topstories`（中位 162）；但相关度仍只有 0.26，因为 HN 是通用技术社区
- 关键词正则粗筛召回只有 51–66%，误杀 18–44 条 → 否决，改用标题级模型判断

**遗留问题**：`cache_hit` 字段原本存布尔值，算不出命中率，已改为存 token 数（前 367 条记录仍是布尔）。

**报告**：[docs/D3-extract-report.md](docs/D3-extract-report.md)

**下一步**：D4 实现 L1 标题级过滤 + bge-m3 向量化 + 窗口内余弦召回。

---

### D4 · 向量化与聚类（发现一个结构性问题）

**做了什么**：
- `app/embed.py`：Cloudflare Workers AI 的 `bge-m3` 为主、百度千帆为备、统一接口
- `scripts/embed_all.py`：367 条全部向量化，1024 维，32 秒
- `scripts/cluster_stats.py`：相似度分布、最相似对、多阈值扫描

**结果**：向量化正常，但**聚类几乎聚不起来**。

- 最近邻相似度中位 0.586，最高 0.877，0.88 以上一条都没有
- 阈值 0.75 只得到 4 个两两成对的簇，0.80 只有 2 个
- 相似度 > 0.75 的配对里，跨源只有 3 对

**根因**：源组合几乎不重叠——中文 AI 媒体、英文通用技术社区、论文三群各说各话。7 天 367 条里"同一事件被两个源报道"只出现 3 次，命中率 0.8%。多源聚合是靠运气，不是靠设计。

**验证的解法**：用 DeepSeek Search API 反查一个已确认事件，一次调用（¥0.005）拿到 10 个来源，含中文智源社区。说明多源可以主动拉齐。

**待决**：是否把架构从"被动聚合"改为"主动补源"。这偏离原 PLAN，等用户确认。

**报告**：[docs/D4-embed-cluster-report.md](docs/D4-embed-cluster-report.md)

---

### D5 · 主动补源（解决 D4 的结构性问题）

**做了什么**：
- `app/deepseek_tools.py`：Search / Fetch 两个工具接口封装，按次计费也进账本
- `app/backfill.py`：三板斧流程 —— 搜索 → 标题级判断 → 正文终审 → 结构化抽取 → 建事件
- `scripts/backfill.py`：CLI，支持 `--seeds N` 与 `--reset`

**结果**：4 个种子事件产出 **21 条多源报道**，每个事件覆盖 **4–6 家站点**。成本 **¥0.116 / 4 事件**，约 ¥0.029 每个事件。按每天 20 个事件算约 ¥17/月。

**设计要点**：三道筛子按单价从低到高排列——搜索（¥0.005）→ 标题判断（¥0.0005）→ 正文终审（¥0.0006）→ 抽取（¥0.001）。贵的步骤只对通过前一道的候选执行。

**修掉三个问题**：
1. 来源数把"条目数"当"站点数"，转载会被重复计数
2. 同一篇稿子的转载没拦住 → 标题三元组 Jaccard + SimHash 双判
3. 搜索摘要贴题但正文是 18 万字合集页 → 加正文级终审，拒掉 3 条

**报告**：[docs/D5-backfill-report.md](docs/D5-backfill-report.md)

**下一步**：D6 抽 20 对跨源配对做人工标注，算出判断器的真实 precision，然后生成事件卡。

---

### 协作与文档

**做了什么**：
- 与朋友分工：数据/AI 管线与部署归我，前端页面归他；接口只开 5 个只读路由，靠 OpenAPI 契约对接
- 写 `docs/COMPARISON.md`：与原教程项目的逐维度差异、每项改动的实测依据、面试口径

**关键约定**：
- 仓库私有，等 README 与部署文档齐备后再转公开
- 服务器只给仓库权限，不给 root、不共用 SSH 密钥、不共享 `.env`
- 前端靠 `sample_events.json` 开发，不依赖后端可运行

---

### D6 · 判定三档化与线索层

**做了什么**：
- 判定器从二分类改为三档：`same_event` / `same_thread` / `unrelated`
- 新增 `app/threads.py`：用主体名做 `thread_key`，带通用词停用表
- `extracted` 表加 `thread_key` 列，355/384 条已填，得到 307 条线索
- 补源逻辑改三档：只有 `same_event` 并入事件卡，`same_thread` 单独入库挂线索

**结果**：
- 9 对人工标注样本上，三档判定与人工**一致 9/9**（二分类时只有 67%）
- 修掉一个真 bug：Gemini 2.0 与 2.5 相隔 25 天，原来被并进同一张事件卡，来源数虚高

**关键认知**：不是模型变好了，是问题定义清楚了。**分类体系错误会伪装成模型能力不足。**

**保留的谨慎**：9 对是高相似度的简单集，不能据此宣称"准确率 100%"。

**报告**：[docs/D6-annotation-result.md](docs/D6-annotation-result.md)

**下一步**：生成事件卡内容（为什么重要 / 分歧点 / 时间线），让前端有东西可展示。

---

### D7 · 事件卡生成

**做了什么**：
- `app/cards.py`：事件卡生成 + 引用校验 + 链接回填 + 给 API/MCP 共用的 `card_to_dict`
- `app/prompts.py` 新增 `EVENT_CARD_SYSTEM` 与 `EventCard` 校验模型
- `event` 表补 `timeline` 列（`disagreements` 已有）
- `scripts/build_cards.py`：生成、打印、导出

**结果**：4 张卡全部生成，**¥0.0258 / 4 张 ≈ ¥0.0065/卡**。导出 `data/sample_events.json`（23KB），前端可直接开发。

| # | 事件 | 来源 | 时间线 | 分歧 |
|---|---|---|---|---|
| 1 | InfiX 发布 209B 开源 MoE | 5 家 | 5 条 | 2 处 |
| 2 | DeepMind Gemini Robotics 2.5 | 6 家 | 5 条 | 2 处 |
| 3 | MSRA 开源 Freehand | 5 家 | 4 条 | 2 处 |
| 4 | 微软升级 Foundry | 4 家 | 3 条 | 1 处 |

**三个发现**：
- 引用必须逐字校验（去空白后包含匹配），否则模型会编引文
- 但校验只能保证"句子存在"，不能保证"句子支撑论点" → 允许"未说明"侧不填引文
- "表述基本一致"不算分歧，要显式删掉

**遗留**：Gemini 卡 `first_seen` 是 11-09（补源找到了 28 天前的原始报道），所以首页时间过滤要按 `last_updated` 而不是 `first_seen`。

**报告**：[docs/D7-event-card.md](docs/D7-event-card.md)

**下一步**：定义 5 个接口契约 + 导出 `frontend/sample_events.json` + 建仓库。

---

## 2026-12-08 · 周二

### D8 · 事件级归并 + 每日管线

**为什么先做归并**：新种子不检查是否已在库里，同一件事跨天会被建成多张卡。跑一个月后库里全是重复，时间线被切碎。这是长期运行的头号风险。

**做了什么**：
- `app/merge.py`：两段式判定——向量最大相似度召回（免费）+ 三档关系判定（¥0.001）
- `scripts/merge_events.py`：`--dry-run` / `--holdout` / `--apply` / `--recall-only`
- `scripts/daily.py`：一条命令跑完 采集 → 抽取 → 归并 → 补源 → 成卡
- `app/sites.py`：站点标识改用域名，修正"几家报道"的口径

**关键设计**：
- 用**最大相似度**而不是均值：均值会被偏题成员稀释造成漏判；最大则"任意一篇像就算候选"，精度交给判定器
- 并入后**不立刻重建卡片**，只标记 `dirty`，收尾统一重建——早期更新没有价值
- 并入时**不补源**：已有事件大概率补过，重复搜索是浪费

**验证**：留一法（从每个事件摘出一个已知成员，看能否并回）**4/4 通过**，花费 ¥0.004。

**今日采集**：192 条新入库（hn 89 / arxiv 69 / infoq 15 / qbitai 9 / solidot 9 / hf 1），130 次请求，0 失败。库存 576 条。

**事件**：5 个，24 篇来源，19 个站点，20 个时间线节点，8 处分歧。

**成本实测印证分时价**：同一张事件卡，上午 11:50（高峰）¥0.0103，昨晚（空闲）¥0.0065——差 1.6 倍。分时计价不是理论，是真账。

**下一步**：MCP stdio 服务器（三个工具）。

---

### 建库与推送

**仓库**：`https://github.com/Residualcanliu/AI-Industry-Intelligence-Radar`（private，main 分支）

**做了什么**：
- 本地 `git init`，提交前扫描确认无密钥（`sk-*` / `cfut_` / `bce-v3` 全部无命中）
- `.gitattributes` 统一换行符（Windows 开发 + Linux 部署，避免服务器上出现 `\r`）
- 分支从 `master` 改为 `main`（与 GitHub 默认及后续 CI 配置一致）
- 远程已有 Initial commit（LICENSE），用 `--allow-unrelated-histories` 合并，未强推

**结果**：推送 58 个文件。远程核验确认无 `.env`、无 `data/`、无 `*.db`、无 `.venv`。

**踩到的坑**：`git fetch` 报 `schannel: server closed abruptly`，`git push` 报 `CONNECT tunnel failed, response 502`。都是本机代理抖动，不是权限问题——重试即通过。用 `git -c http.version=HTTP/1.1` 可绕开 schannel 的 TLS 问题。

---

### CI 建立

**做了什么**：
- `pyproject.toml`：显式配 ruff 规则集（E4/E7/E9/F/I/UP/B），不追满分风格
- `requirements.txt` 补全（原来缺 openai 与 numpy）+ 新增 `requirements-dev.txt`
- `.github/workflows/backend-ci.yml`：ruff + unittest，按路径过滤触发
- `.github/workflows/frontend-ci.yml`：给前端协作者的模板，前端未就绪时自动跳过

**结果**：两个工作流均 **success**。前端那个 4 个步骤 skipped，是"跳过"不是"假通过"。

**踩到的坑**：`hashFiles()` 不能写在 job 级 `if` 里。GitHub 在解析阶段直接拒绝整个工作流文件，表现为"0 秒失败 + 没有 job + 工作流名显示成文件路径"。改成 step 级守卫后正常。已记入 PITFALLS 第 24 条。

**顺带**：ruff 自动修复 75 处（多为 `timezone.utc` → `UTC`），4 处手工修；改完跑了模块导入与事件卡读取冒烟，确认运行时没坏。

---

### MCP 服务器（本地 stdio）

**做了什么**：
- `mcp_server/server.py`：三个只读工具（search_events / get_event / get_thread）
- `mcp_server/run.py`：入口，手动把项目根插进 `sys.path`，任何目录启动都能跑
- `scripts/mcp_probe.py`：不依赖客户端走完整 JSON-RPC 的自检脚本
- `app/threads.py` 加中英文别名（google/谷歌），避免同一主体分裂成两条线索
- `.mcp.json`（已 gitignore）：本机 Claude Code 配置

**关键决定**：
- 包名用 `mcp_server` 而不是 `mcp`——后者是官方 SDK 的包名，同名目录会把它遮住
- SDK 装的是 2.x，`FastMCP` 已改名 `MCPServer`，`structured_output=False` 关掉结果包装
- 数据库只读打开（`file:...?mode=ro`），调用方改不了数据
- 查不到返回空对象而不是报错，模型可以继续对话

**自检结果**：握手、工具清单、四次调用（含查不存在的事件返回 `{}`）全部通过。

**踩到的坑**：`thread_key` 在 `extracted` 表而不是 `event` 表，第一版 SQL 直接报 `no such column`；列表返回被协议层拆成多个 content 块，改成 `{count, events}` 单对象。

**下一步**：写 `ai-event-digest` Skill。

---

### 官方源专项补源（接入测试暴露的问题）

**怎么发现的**：把 MCP 接进 Claude 试跑，它分析 Gemini 那条事件时自己指出"事件库没有收录 DeepMind 官方 blog 原文，以上判断基于 6 家二手来源的交叉比对"。

核查属实：事件 #2 的 6 家全是二手媒体，没有一手来源。而"某数字只有一家写了、官方没写"这类分歧判断，没有官方原文根本立不住。

**做了什么**：
- `app/official.py`：主体 → 官方域名白名单 → `site:域名` 限定搜索补一次
- `backfill.py` 在建事件后自动调用（只在该事件还没有官方源时跑）
- `scripts/backfill_official.py`：存量修复

**结果**：事件 #2 从 6 家变 **7 家**（补入 blog.google），分歧从 2 处变 **3 处**，新增"是否已对外提供及面向谁"这条——正是有了官方口径才能判出来的。

**两个硬边界**（不是代码问题）：
- `infix.ai` 小站没被搜索引擎索引，`site:` 搜不到
- `cloud.google.com` 文档页是 JS 渲染，正文抽取 0 字，被 `MIN_BODY` 过滤

**教训**：官方源是"有则更好"而不是"必须有"，缺了就在卡片里如实反映来源结构。已记入 PITFALLS 25、26 条。

---

### 定位收窄到 AI 工程师 + Skill + 配色

**定位决定**：服务对象定为 **AI 工程师**（而非 AI 产品经理）。理由：现有数据已偏工程（研究论文 27% + 模型发布 + 开源框架），转产品要向融资/政策补源等于重做一半；且自己能判断"有没有用"。

**提示词改动**：
- `SYSTEM_EXTRACT`：importance 按"对工程师有没有用"打分，融资/人事默认不超过 3
- `EVENT_CARD_SYSTEM`：读者声明为工程师，`why_it_matters` 写能力边界、是否开源/有 API、与上代差异；`summary` 要求写清数字口径

**效果**（事件 #1）："基座权重以 MIT 协议在 Hugging Face 开放……但数据与代码目前只是分阶段开源计划，IPC 为自定义指标，80.59 分等成绩均为官方自评，接入前需自行复测。"——从"行业意义"变成"接入前要自己复测"。

**新增**：
- `skills/ai-event-digest/SKILL.md`：工程师版简报技能，三条硬约束（链接必须真实、分歧原样引用、查不到不许反推）
- `scripts/render_preview.py` 配色：重要度五档蓝灰色阶（不用红绿，避免涨跌误读）、官方来源标签、时间线最新一条高亮

**全量重建**：5 张卡按新提示词重建，¥0.0428。分歧总数 9 → 11。

---

### 搜索层 + 历史回填 + 三个管线 bug

**搜索层**（`app/search/`）：baidu / tavily / deepseek 三个实现，统一 Hit 契约。
- 百度千帆 `POST /v2/ai_search`：0.5–0.9s，返回带精确 `date`，50 次/天免费
- Tavily：3.8–5.7s，英文强、中文弱，1000 次/月免费
- 三家 URL 重合度 **0%**——索引池完全不同，可以叠加用

**历史回填**（`scripts/backfill_history.py`）：用搜索 API 突破 RSS 只给最近 20 条的限制。
7 天窗口、8 个查询词、两服务各跑一次：112 候选 → **48 条入库**，¥0.062。
正文抓取失败率 40%（JS 渲染页、付费墙）。

**走的这一趟暴露三个 bug，全部修复**：

1. 归并只在批处理跑一次 → 同批内重复建卡：MiniMax M4 4 张、AWS Ergo 3 张
   修：`backfill_one` 建事件前先跑 `merge.evaluate`
2. 管线缺向量化步骤 → 379 条无向量，归并静默判"新建"
   修：`daily.py` 在抽取与归并之间插 `embed_all.py`，5 步变 6 步
3. 历史重复事件无清理手段
   修：`scripts/dedupe_events.py`，事件两两比对 + 判定 + 合并空壳

**去重结果**：15 个事件 → **10 个**。MiniMax M4 四合一、Ergo 三合一。

**当前库存**：822 条条目、10 个事件、60 条关联、35 个站点、47 个时间线节点、25 处分歧。
前端样例 `data/sample_events.json`（52KB）已刷新。

### 链路体检（scripts/health.py）

九段工序、19 项检查，全部可从库里查出数字，不靠"看起来没问题"。

| 段 | 检查 |
|---|---|
| S1 采集 | 源数量、最近采集距今 |
| S2 去重 | 跨源重复标记、指纹留存率 |
| S3 抽取 | 待抽取积压、已抽取比例、低相关度占比 |
| S4 向量 | 缺失数、维度一致性 |
| S5 归并 | 疑似重复事件对、事件总数 |
| S6 补源 | 平均来源数、单源事件数 |
| S7 官方源 | 有一手来源的事件比例 |
| S8 成卡 | 缺卡、待重建、时间线顺序、引文覆盖 |
| S9 输出 | 导出与库一致 |

**结果**：PASS 19 / WARN 0 / FAIL 0。

**已接入每日管线第 7 步**，FAIL 时非零退出，让定时任务能感知"这轮跑坏了"。

**盲区**（体检查不到的）：摘要是否忠实原文、打分准不准、0.70–0.82 之间的漏合并、分歧是否真分歧。
结构完整 ≠ 内容可信，这两个结论不能混着说。

---

## 2026-12-09 · 周三

### D9 · 第一次完整跑通每日管线（无人工干预）

`python scripts/daily.py` 七步跑完，**5.3 分钟、¥0.20**：

| 步 | 耗时 | 结果 |
|---|---|---|
| 采集 | 45.6s | 822 → 986 条（+164） |
| 抽取 | 129.1s | 974 条已抽取，积压 0 |
| 向量化 | 20.4s | 缺向量 0 |
| 归并 | 6.3s | 无重复事件 |
| 补源 | 110.9s | 事件 10 → 11 |
| 成卡 | 3.8s | 缺卡 0 |
| 体检 | 0.9s | 20 项全通过 |

**抓到两个问题**：

1. **导出只含本次生成的卡片**（`--export` 用的是"本次 ids"而不是"全部事件"）。
   这就是昨天 S9 报 WARN 的真正原因——不是数据旧，是导出范围写错了。
2. **11 个事件重要度全是 4**。一度以为打分退化，查下来是结构性的：
   每张卡独立生成，看不到其他卡，天然没有"相对高低"。
   修法不是硬拉分数，而是给一个可解释的合成排序键 `heat = 来源数×2 + 官方源×2 + 分歧数`，
   并把体检项从"重要度区分度"改成"排序区分度"（看 重要度×来源数 的组合是否分散）。

**当前**：986 条、11 个事件、63 篇来源、37 个站点、47 个节点、28 处分歧、体检 20 项全通过。

---

## 2026-12-09 · MCP 远程化完成

公网 `https://radar.gchcanliuweb.xyz/mcp` 已可用，Streamable HTTP + Bearer 鉴权。

**验证（从外部机器打）**：
```
GET  /health                    → {"ok":true}
POST /mcp 无 token               → 401
POST /mcp 有 token（未 initialize）→ 400
完整客户端链路                    → 握手 + 三工具 + 真实数据全通
```

**踩的两个坑**：

1. `requirements.txt` 里没有 `mcp`。我本地手动 pip install 装的，没落进依赖清单，
   服务器 venv 缺包，服务一启动就 `ModuleNotFoundError`，exit 1。
   教训：**先写 requirements，再 pip install**，写反了必然漏。
2. 装完依赖后 `Restart=always` 让服务自己起来了，手动再跑一次反而报
   `address already in use` —— 这个报错本身说明服务已经在跑。

**部署形态（三个消费面，同一份数据）**：
| 面 | 入口 | 用途 |
|---|---|---|
| 网页 | `https://radar.gchcanliuweb.xyz/` | 人看 |
| HTTP API | `/api/*` → 8756 | 前端（朋友的 Next.js） |
| MCP | `/mcp` → 8757 | Claude 等 AI 客户端 |
