"""MCP 服务器自检：直接走 JSON-RPC，不依赖任何客户端。

用途有两个：
  1. 改完服务器代码先跑这个，比开客户端快
  2. 想看清"协议到底传了什么"的时候，加 --verbose 打印原始报文

    python scripts/mcp_probe.py
    python scripts/mcp_probe.py --verbose
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent


def send(proc: subprocess.Popen, payload: dict, verbose: bool) -> dict | None:
    line = json.dumps(payload, ensure_ascii=False)
    if verbose:
        print(f"→ {line[:160]}")
    proc.stdin.write(line + "\n")
    proc.stdin.flush()
    if payload.get("id") is None:  # 通知没有响应
        return None
    # 逐行读，跳过日志行
    for _ in range(40):
        raw = proc.stdout.readline()
        if not raw:
            return None
        raw = raw.strip()
        if not raw.startswith("{"):
            if verbose:
                print(f"  (非 JSON 输出) {raw[:100]}")
            continue
        msg = json.loads(raw)
        if verbose:
            body = json.dumps(msg, ensure_ascii=False)
            print(f"← {body[:220]}{'…' if len(body) > 220 else ''}")
        return msg
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    proc = subprocess.Popen(
        [sys.executable, str(BASE / "mcp_server" / "run.py")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", bufsize=1,
    )
    try:
        # 1. 握手
        init = send(proc, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "probe", "version": "0.1"},
            },
        }, args.verbose)
        if not init:
            print("握手失败，服务器没有响应")
            return
        info = init["result"]["serverInfo"]
        print(f"✓ 握手成功：{info['name']} / 协议 {init['result']['protocolVersion']}")

        send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"}, args.verbose)

        # 2. 工具清单
        tools = send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, args.verbose)
        names = [t["name"] for t in tools["result"]["tools"]]
        print(f"✓ 工具清单：{', '.join(names)}")

        # 3. 逐个调用
        cases = [
            ("search_events", {"query": "", "window": "7d", "limit": 3}),
            ("search_events", {"query": "机器人", "window": "7d", "limit": 3}),
            ("get_event", {"event_id": 2}),
            ("get_thread", {"thread_key": "google", "days": 60}),
        ]
        for i, (name, arguments) in enumerate(cases, start=3):
            msg = send(proc, {
                "jsonrpc": "2.0", "id": i, "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }, args.verbose)
            if not msg or "result" not in msg:
                print(f"✗ {name} 失败：{json.dumps(msg, ensure_ascii=False)[:200]}")
                continue
            content = msg["result"].get("content") or []
            text = content[0]["text"] if content else ""
            if msg["result"].get("isError"):
                print(f"✗ {name} 返回错误：{text[:160]}")
                continue
            data = json.loads(text) if text[:1] in "[{" else text
            if isinstance(data, dict) and "events" in data:
                print(f"✓ {name}({arguments}) → {data.get('count', 0)} 条")
                for d in data["events"][:2]:
                    print(f"    · {d.get('title', '')[:40]}")
            else:
                print(f"✓ {name}({arguments}) → 「{data.get('title', '')[:32]}」"
                      f" 时间线 {len(data.get('timeline', []))} 条")

        # 4. 查一个不存在的东西，验证"不编造"
        msg = send(proc, {
            "jsonrpc": "2.0", "id": 99, "method": "tools/call",
            "params": {"name": "get_event", "arguments": {"event_id": 999999}},
        }, args.verbose)
        text = (msg.get("result", {}).get("content") or [{}])[0].get("text", "") if msg else ""
        print(f"✓ 查询不存在的事件 → {text or '空对象'}（应为空，不能编造）")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        err = proc.stderr.read()
        if err and args.verbose:
            print("\n服务器 stderr：\n" + err[-800:])


if __name__ == "__main__":
    main()
