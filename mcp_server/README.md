# MCP 服务器

把事件库按标准协议暴露给 AI 客户端。**只读**，不提供任何写入接口。

## 三个工具

| 工具 | 用途 | 返回 |
|---|---|---|
| `search_events(query, window, limit)` | 按关键词与时间窗检索 | `{count, events[]}`，每条约 100 token |
| `get_event(event_id)` | 取一张完整事件卡 | 摘要 / 为什么重要 / 时间线 / 多源 / 分歧 |
| `get_thread(thread_key, days)` | 某主体的最近事件序列 | `{thread_key, count, events[]}` |

`window` 支持 `24h` / `3d` / `7d` / `30d` 这类写法。`thread_key` 从 `search_events` 的返回值里取，例如 `openai`、`google`（中文"谷歌"会自动归到同一组）。

设计取舍见 [../docs/MCP-SKILL-BOUNDARY.md](../docs/MCP-SKILL-BOUNDARY.md)：工具描述只讲"何时调用、返回多大、查不到怎么办"，不讲日报格式——那是 Skill 的职责。

## 安装

```bash
pip install -r requirements-mcp.txt
```

需要本地已有事件库（`data/radar.db`）。没有的话先跑 `python scripts/daily.py`。

## 客户端配置

用**绝对路径**指向 `run.py`，不要用 `python -m mcp_server`：
客户端配置里通常没有工作目录的概念，`-m` 依赖 cwd 在项目根，配错会报
`No module named mcp_server`，而这个错误很难看出是路径问题。

```json
{
  "mcpServers": {
    "ai-radar": {
      "command": "D:/canliu-work/ai-radar/.venv/Scripts/python.exe",
      "args": ["D:/canliu-work/ai-radar/mcp_server/run.py"],
      "env": {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

`PYTHONUTF8` 与 `PYTHONIOENCODING` 不是可选项：Windows 下标准输入输出默认不是 UTF-8，
中文内容会在 stdio 里变成乱码，报错还看不出来原因。

Linux / macOS 把 `command` 换成项目内 venv 的 `python` 路径即可。

## 自检

不依赖任何客户端，直接走 JSON-RPC：

```bash
python scripts/mcp_probe.py            # 摘要
python scripts/mcp_probe.py --verbose  # 打印每条报文
```

预期输出：

```
✓ 握手成功：ai-industry-intelligence-radar / 协议 2025-06-18
✓ 工具清单：search_events, get_event, get_thread
✓ search_events → 3 条
✓ get_event → 「DeepMind发布Gemini Robotics 2.5并开源」 时间线 6 条
✓ 查询不存在的事件 → {}（应为空，不能编造）
```

最后一条是刻意的：**查不到时必须返回空，不能编造**。

## 数据时效

- 数据由后台管线每天更新（默认 12:30），因此**最新事件可能滞后数小时**
- 返回里带 `last_updated`，回答"刚刚发生了什么"时应当参考它
- 库是只读打开的（`file:...?mode=ro`），调用方改不了数据

## 已知限制

- 关键词检索是字面匹配，中文同义词（"机器人" vs "Robotics"）靠成员抽取结果兜底，不是真正的语义检索
- 线索键按主体名归一化，中英文别名只覆盖常见公司；小语种或新公司可能分裂成两条线索
- 不支持分页，单次最多返回 50 条
