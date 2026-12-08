# D2 采集管线报告

> 执行时间：2026-12-07 15:00–15:20（GMT+8）
> 代码：`app/` + `scripts/collect.py`
> 数据库：`data/radar.db`（SQLite，WAL）

---

## 1. 完成情况

D2 目标是"建表 + 适配器 + 首灌"，已全部完成并可重复执行。

```
app/
  config.py       参数集中管理（换机器只改这个文件）
  schema.sql      7 张表：source_state / raw_item / extracted / event
                  / event_item / annotation / llm_call
  db.py           SQLite 访问、游标读写、两级去重查询
  models.py       FetchedItem(dataclass) + RawItemIn(Pydantic)
  normalize.py    URL 规范化 / SimHash / 时间戳校验
  fetcher.py      同域限流 + 有界重试
  extract.py      trafilatura 正文抽取（线程池，2 并发）
  sources/
    base.py       SourceAdapter 协议
    feed.py       RSS/Atom 通用适配器 + arXiv 准入门槛
    hn.py         Hacker News（ID 水位增量）
scripts/collect.py  管线：拉取 → 规范化 → 去重 → 补正文 → 校验 → 入库 → 推进游标
tests/test_normalize.py  13 个用例，全过
```

---

## 2. 首灌结果（干净库，7 天窗口）

| 源 | 抓取 | 入库 | 正文成功 | 时区校正 | 质量分布 |
|---|---|---|---|---|---|
| hn | 120 | 120 | — | 0 | title_only 116 / full 4 |
| arxiv | 64 | 64 | — | 0 | abstract 64 |
| infoq | 20 | 20 | 19 | 11 | full 19 / abstract 1 |
| solidot | 20 | 20 | 20 | 0 | full 20 |
| qbitai | 10 | 10 | 10 | 0 | full 10 |
| openai | 15 | 15 | — | 0 | abstract 15 |
| hf_mirror | 11 | 11 | — | 0 | title_only 11 |
| **合计** | **260** | **260** | **49** | **11** | full 53 / abstract 80 / title_only 127 |

抓取成本：**177 次 HTTP 请求，0 次重试，0 次失败，约 20 秒**。

## 3. 增量验证

紧接着再跑一次同一命令：

```
抓取 0 / 入库 0 / HTTP 请求 7 次
```

七个源各一次列表请求，全部被游标挡在门外。**首灌 177 请求 → 日常 7 请求**，这是"增量而非全量"最直接的证据，也能直接写进简历。

---

## 4. 过程中发现并修掉的两个 bug

### 4.1 SimHash 溢出
64 位无符号指纹大于 2^63 时，SQLite 的 `INTEGER`（有符号）直接抛 `OverflowError`。
修法：入库前转有符号，读取时转回无符号（`to_signed64` / `to_unsigned64`）。

### 4.2 游标被写进未来
InfoQ 的时间戳需要减 8 小时，但校正原本发生在**入库时**，而**游标是在适配器里算的**。
结果游标写成 `14:00`，校正后的数据是 `06:00`——接下来 8 个小时，InfoQ 的新文章会被全部当成旧闻跳掉，且没有任何报错。

修法：把时区校正上移到适配器层，让游标和入库值用同一个时间。事后校验七个源的 `MAX(published_at)` 与 `cursor` 全部一致。

> 这个 bug 值得单独记一笔：它静默、不报错、只表现为"这个源好像没更新了"。
> 数据管线里最难查的就是这一类，所以每条时间相关的校验都要有断言。

---

## 5. 已知问题（进 D3 前必须处理）

**HN 有 116/120 是 `title_only`。** 因为 HN 大多是外链，正文不在 HN 站内。如果 Direct 拿标题去做 L2 抽取，信息量必然不足。

处理方案（不增加 120 次请求）：用 HN 的 `score` 与 `descendants` 做先验，**只对 score 过线的条目补抓正文**。这样既控制了请求量，又把"社区投票"变成了一个免费的重要性信号——这也是后面事件卡排序要用的输入。

其余质量分布是合理的：arxiv 用摘要（abstract）足够，qbitai/infoq/solidot 全部拿到全文。

**"同源重复率 0%" 现在还不能说明问题。** 首灌是干净库，本来就没有重复。这个指标要跑几天、并且有跨源转载之后才有意义，预计在 D6 前后趋于稳定。

---

## 6. 下一步（D3）

1. 接 `deepseek-flash`，用 JSON Output + Pydantic 校验做 L2 结构化抽取（topic / entities / key_claim / relevance）。
2. 先写 `llm_call` 记账逻辑，每一次调用都落 token 与费用——成本面板的地基要在第一天就打好，不能事后补。
3. 用 20 条人工标注样本验证 prompt，先算准确率再谈优化。
4. HN 高分条目补抓正文的规则，一并放进 D3。
