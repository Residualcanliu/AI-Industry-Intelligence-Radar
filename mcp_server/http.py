"""MCP 的 HTTP 入口（Streamable HTTP）。

stdio 只能本机进程调用；要让别人用（Claude Desktop 远程、别人的 Claude Code、网页客户端），
必须走 HTTP。

三件事必须做对：

1. **鉴权**。公开在公网上的 MCP 等于把库敞开。这里要求 Bearer token，
   没配 token 直接拒绝启动——宁可起不来，也不要裸奔。

2. **DNS rebinding 保护**。SDK 默认只允许 localhost 的 Host 头，
   经 Caddy 反代过来 Host 是公网域名，不显式加白名单会被拒（403）。

3. **只监听 127.0.0.1**。公网入口交给 Caddy，进程不直接暴露端口。

启动：
    python -m mcp_server.http
环境变量：
    MCP_TOKEN   必填，客户端用 Authorization: Bearer <token>
    MCP_HOSTS   可选，逗号分隔的允许 Host（默认含 radar.gchcanliuweb.xyz 与本地）
    MCP_PORT    可选，默认 8757
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

from mcp_server.server import server  # noqa: E402

DEFAULT_HOSTS = "radar.gchcanliuweb.xyz,127.0.0.1:8757,localhost:8757,127.0.0.1,localhost"


def _json(status: int, message: str) -> tuple[int, dict[str, str], bytes]:
    import json

    body = json.dumps(
        {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": message}},
        ensure_ascii=False,
    ).encode()
    return status, {"content-type": "application/json"}, body


class BearerAuth:
    """最外层 ASGI 中间件：只校验 http 请求，lifespan 原样放过。"""

    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        # /health 不校验：给 Caddy 或监控探活用，不暴露任何数据
        if scope.get("path") == "/health":
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            })
            await send({"type": "http.response.body", "body": b'{"ok":true}'})
            return

        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        if headers.get("authorization", "") != f"Bearer {self.token}":
            status, hdrs, body = _json(401, "unauthorized")
            await send({
                "type": "http.response.start",
                "status": status,
                "headers": [(k.encode(), v.encode()) for k, v in hdrs.items()],
            })
            await send({"type": "http.response.body", "body": body})
            return

        return await self.app(scope, receive, send)


def build_app():
    token = os.getenv("MCP_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "缺少 MCP_TOKEN。远程 MCP 必须鉴权，拒绝以无鉴权方式启动。\n"
            "生成一个并写入 .env：python -c \"import secrets;print(secrets.token_urlsafe(32))\""
        )

    hosts = [h.strip() for h in os.getenv("MCP_HOSTS", DEFAULT_HOSTS).split(",") if h.strip()]
    inner = server.streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=hosts,
            allowed_origins=[f"https://{h}" for h in hosts if "." in h],
        ),
        host="127.0.0.1",
    )
    return BearerAuth(inner, token)


def main() -> None:
    uvicorn.run(
        build_app(),
        host="127.0.0.1",
        port=int(os.getenv("MCP_PORT", "8757")),
        log_level="warning",
    )


if __name__ == "__main__":
    main()
