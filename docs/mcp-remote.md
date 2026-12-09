# MCP 远程接入

把事件库做成别人能用的 MCP 服务。两种接入方式，按场景选。

| 方式 | 地址 | 适用 | 鉴权 |
|---|---|---|---|
| **stdio**（本机） | 进程内 | 自己开发调试 | 无（不经过网络） |
| **Streamable HTTP**（远程） | `https://radar.gchcanliuweb.xyz/mcp` | 给别人用、跨设备 | Bearer token |

## 一、远程服务怎么跑

服务本身由 `mcp_server/http.py` 提供，只监听 `127.0.0.1:8757`，公网入口经 Caddy。

```bash
cd /opt/radar
# 1. 生成 token（只做一次）
python -c "import secrets;print('MCP_TOKEN=' + secrets.token_urlsafe(32))" >> .env
chmod 600 .env

# 2. 起服务
sudo systemctl enable --now radar-mcp
systemctl is-active radar-mcp
```

自检（不需要客户端）：

```bash
curl -s http://127.0.0.1:8757/health          # {"ok":true}
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8757/mcp \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'      # 401，未带 token
```

### Caddy 配置

```caddy
radar.gchcanliuweb.xyz {
    encode gzip
    handle /mcp* {
        reverse_proxy 127.0.0.1:8757
    }
    handle /health {
        reverse_proxy 127.0.0.1:8757
    }
    handle {
        reverse_proxy 127.0.0.1:8756
    }
}
```

`handle` 有顺序：具体路径在前，兜底放最后。`/api/*` 与 `/` 仍然由 8756 处理，互不影响。

## 二、客户端怎么接

### Claude Code

```bash
claude mcp add --transport http ai-radar https://radar.gchcanliuweb.xyz/mcp \
  --header "Authorization: Bearer <你的 MCP_TOKEN>"
```

查看是否连上：会话里输入 `/mcp`。

### Claude Desktop

桌面版对远程 MCP 的支持依赖版本，稳妥的做法是用 `mcp-remote` 做本地桥接：

```json
{
  "mcpServers": {
    "ai-radar": {
      "command": "npx",
      "args": [
        "-y", "mcp-remote",
        "https://radar.gchcanliuweb.xyz/mcp",
        "--header", "Authorization: Bearer ${RADAR_MCP_TOKEN}"
      ],
      "env": { "RADAR_MCP_TOKEN": "<你的 token>" }
    }
  }
}
```

### 本机 stdio（开发用，不变）

```json
{
  "mcpServers": {
    "ai-radar": {
      "command": "D:/canliu-work/ai-radar/.venv/Scripts/python.exe",
      "args": ["D:/canliu-work/ai-radar/mcp_server/run.py"],
      "env": { "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8" }
    }
  }
}
```

## 三、三个工具

| 工具 | 用途 | 返回 |
|---|---|---|
| `search_events(query, window, limit)` | 按关键词与时间窗检索 | `{count, events[]}`，每条约 100 token |
| `get_event(event_id)` | 一张完整事件卡 | 概括 / 重要性 / 时间线 / 多源 / 分歧 |
| `get_thread(thread_key, days)` | 某主体的最近事件序列 | `{thread_key, count, events[]}` |

和 HTTP API 共用 `app/queries.py` 的取数逻辑，口径一致。

## 四、四道安全措施

**一、必须鉴权。** 没配 `MCP_TOKEN` 时进程直接退出，不会以裸奔状态启动。

**二、只监听 127.0.0.1。** 公网只能经 Caddy 的 `/mcp` 进来，端口不暴露。

**三、DNS rebinding 保护。** SDK 默认只认 localhost 的 Host 头，反代过来的公网域名会被拒。已在 `MCP_HOSTS` 里显式加白名单（`radar.gchcanliuweb.xyz` 等）。

**四、只读。** 三个工具都是查询，没有写入接口；数据库以 `mode=ro` 打开。

## 五、自检脚本

```bash
# 本机远程链路（读 .env 里的 MCP_TOKEN）
python scripts/mcp_remote_probe.py

# 打公网
python scripts/mcp_remote_probe.py --url https://radar.gchcanliuweb.xyz/mcp
```

预期：

```
✓ 握手成功：ai-industry-intelligence-radar / 协议 2025-11-25
✓ 工具清单：search_events, get_event, get_thread
✓ search_events → 2 条
✓ get_event → 「AWS 发布 1.1 万亿参数开放权重模型 Ergo」 时间线 5 条
✓ get_thread → 2 条
```

## 六、已知限制

- **单 token，没有按用户区分。** 谁拿到 token 都能查全部数据。要分权限得换 OAuth，当前规模不值当。
- **没有限流。** Caddy 侧可以加 `rate_limit`，暂未配。
- **会话是内存态。** 服务重启后客户端需要重连（`Restart=always` 会自动拉起进程）。
- **数据每天更新一次**，远程调用看到的是最近一次跑批的结果。
