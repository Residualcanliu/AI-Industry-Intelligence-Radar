"""MCP 服务器包。

注意：包名是 mcp_server 而不是 mcp —— 后者是官方 SDK 的包名，
用同名目录会把它遮住，导致 `from mcp.server.mcpserver import MCPServer` 直接失败。
这个坑踩过一次，记在这里。
"""
