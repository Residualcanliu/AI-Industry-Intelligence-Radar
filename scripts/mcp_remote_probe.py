"""通过 Streamable HTTP 调用远程 MCP，验证三个工具。

    python scripts/mcp_remote_probe.py                       # 用 .env 里的 MCP_TOKEN，连本机 8757
    python scripts/mcp_remote_probe.py --url https://radar.gchcanliuweb.xyz/mcp
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BASE / ".env")

from mcp.client.session import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8757/mcp")
    args = ap.parse_args()

    token = os.getenv("MCP_TOKEN", "")
    if not token:
        print("缺少 MCP_TOKEN")
        return

    import httpx2

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, timeout=30, follow_redirects=True
    ) as http_client:
        async with streamable_http_client(args.url, http_client=http_client) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
                proto = getattr(init, "protocol_version", None) or getattr(init, "protocolVersion", "")
                print(f"✓ 握手成功：{info.name} / 协议 {proto}")

                tools = await session.list_tools()
                names = [t.name for t in tools.tools]
                print(f"✓ 工具清单：{', '.join(names)}")

                r = await session.call_tool("search_events", {"window": "7d", "limit": 2})
                payload = json.loads(r.content[0].text)
                print(f"✓ search_events → {payload['count']} 条")
                for it in payload["events"][:2]:
                    print(f"    · {it['title'][:40]}")

                r = await session.call_tool("get_event", {"event_id": 12})
                card = json.loads(r.content[0].text)
                print(f"✓ get_event → 「{card['title'][:28]}」 时间线 {len(card['timeline'])} 条")

                r = await session.call_tool("get_thread", {"thread_key": "google", "days": 60})
                th = json.loads(r.content[0].text)
                print(f"✓ get_thread → {th['count']} 条")


if __name__ == "__main__":
    asyncio.run(main())
