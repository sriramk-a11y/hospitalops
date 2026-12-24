"""Our own MCP adapter: the only way the workflow reaches data and policies.

langchain-mcp-adapters still needs mcp below version 2 (ADR-003), so this small class
does the job instead. It starts each MCP server, checks every call against an
allow-list, and turns an MCP error into a typed ToolFailed that becomes an evidence gap.
"""

import asyncio
import json
import os
import signal
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.server import MCPServer
from opentelemetry import trace

tracer = trace.get_tracer("hospitalops.mcp")

# Which server owns each tool. A tool missing here cannot be called at all.
SERVERS = {
    "compute_kpi": "analytics",
    "compare_periods": "analytics",
    "detect_anomalies": "analytics",
    "trend_test": "analytics",
    "get_waits_by_hour": "hospital_data",
    "search_policies": "knowledge",
    "render_report": "reporting",
}
# Which tools each kind of step may use. Every tool is named, so a new one starts with none.
DATA_TOOLS = frozenset(
    {"compute_kpi", "compare_periods", "detect_anomalies", "trend_test", "get_waits_by_hour"}
)
POLICY_TOOLS = frozenset({"search_policies"})
REPORT_TOOLS = frozenset({"render_report"})  # the API's download, never a workflow run

SECRETS = frozenset({"GROQ_API_KEY", "SESSION_SECRET"})  # no MCP server needs these

# Test hooks, read from the environment so they also work in a separate process.
CALL_LOG = "HOSPITALOPS_CALL_LOG"  # append a line for every call that starts and ends
CRASH_AT_CALL = "HOSPITALOPS_CRASH_AT_CALL"  # kill this process when call n starts


class ToolFailed(Exception):
    """The server refused or failed the call. The run carries on with a gap."""


class McpTools:
    def __init__(self, clients: Mapping[str, Client]) -> None:
        self.clients = clients
        self.started = 0
        self.log = Path(path) if (path := os.environ.get(CALL_LOG)) else None
        self.crash_at = int(os.environ.get(CRASH_AT_CALL, "0"))

    @classmethod
    @asynccontextmanager
    async def connect(
        cls, servers: Mapping[str, MCPServer | StdioServerParameters]
    ) -> AsyncIterator["McpTools"]:
        async with AsyncExitStack() as stack:
            clients = {
                name: await stack.enter_async_context(Client(server))
                for name, server in servers.items()
            }
            yield cls(clients)

    @staticmethod
    def stdio_servers(
        tools: frozenset[str] = DATA_TOOLS | POLICY_TOOLS, **extra_env: str
    ) -> dict[str, StdioServerParameters]:
        """The servers behind these tools, each in its own process. Our secrets stay here."""
        env = {key: value for key, value in os.environ.items() if key not in SECRETS} | extra_env
        return {
            name: StdioServerParameters(
                command=sys.executable, args=["-m", f"mcp_servers.{name}"], env=env
            )
            for name in {SERVERS[tool] for tool in tools}
        }

    def record(self, call_id: str, event: str) -> None:
        if self.log:
            line = {"pid": os.getpid(), "call_id": call_id, "event": event}
            with self.log.open("a") as file:
                file.write(json.dumps(line) + "\n")

    async def call(
        self, tool: str, arguments: Mapping[str, Any], *, call_id: str, allowed: frozenset[str]
    ) -> Any:
        if tool not in allowed or tool not in SERVERS:
            raise ToolFailed(f"{tool} is not allowed here")
        self.started += 1
        if self.started == self.crash_at:
            # Give calls already running time to finish and be saved, then die hard.
            await asyncio.sleep(2)
            os.kill(os.getpid(), signal.SIGKILL)
        with tracer.start_as_current_span(f"mcp {tool}") as span:
            span.set_attribute("mcp.server", SERVERS[tool])
            span.set_attribute("hospitalops.call_id", call_id)
            self.record(call_id, "start")
            result = await self.clients[SERVERS[tool]].call_tool(tool, dict(arguments))
            span.set_attribute("mcp.is_error", result.is_error)
            if result.is_error:
                text = " ".join(getattr(block, "text", "") for block in result.content)
                raise ToolFailed(text.strip() or f"{tool} failed")
            self.record(call_id, "done")
        content = result.structured_content or {}
        return content["result"] if set(content) == {"result"} else content
