"""An MCP server built on the official SDK, for `make conformance`.

Runs under the SDK's Python (MCP_SDK_PYTHON: a test-only virtualenv with `mcp`
2.3.0+), never under mtv's:

    "$MCP_SDK_PYTHON" tests/sdk_server.py

It serves MCP 2026-07-28 on stdio with a few tools shaped like 10km's:
loop.changes {since?} -> {token, changed}; loop.live -> an object; echo {text}
-> {text}; and fail, which always returns isError. Exits 2 if the SDK can't be
imported. Return types are dict[str, Any], which the SDK sends as the
structuredContent itself (a bare `dict` is unstructured; typing.Dict gets wrapped
in {"result": ...}).
"""
import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError as e:
    print(f"sdk_server: the official MCP SDK isn't importable from {sys.executable} ({e})",
          file=sys.stderr)
    sys.exit(2)

TOKEN = "sdk-token-1"

server = MCPServer(name="sdk-conformance", version="1.0", instructions="SDK conformance server")


@server.tool(name="loop.changes", description="Whether anything changed since a token.")
def loop_changes(since: str = "") -> dict[str, Any]:
    return {"token": TOKEN, "changed": since != TOKEN}


@server.tool(name="loop.live", description="A live summary.")
def loop_live() -> dict[str, Any]:
    return {"id": "alpha", "name": "alpha", "cycle": None, "sessions": []}


@server.tool(name="echo", description="Returns its text.")
def echo(text: str) -> dict[str, Any]:
    return {"text": text}


@server.tool(name="fail", description="Always fails.")
def fail() -> dict[str, Any]:
    raise ToolError("Can't read loop.db: conformance failure")


if __name__ == "__main__":
    server.run("stdio")
