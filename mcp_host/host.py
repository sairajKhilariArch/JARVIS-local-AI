"""MCP stdio client host.

Each server runs as a local child process. The client speaks MCP over its
standard input and output. One background thread owns the asyncio loop, so
the rest of JARVIS can call MCP tools from normal synchronous code.
"""

import asyncio
import json
import os
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path


def _clean_text(value, limit=2000):
    return str(value or "").strip()[:limit]


@dataclass(frozen=True)
class McpToolSpec:
    """One tool published by an MCP server."""

    server: str
    name: str
    description: str
    input_schema: dict = field(default_factory=dict)
    annotations: dict = field(default_factory=dict)

    @property
    def read_only(self):
        hint = self.annotations.get("readOnlyHint")

        if hint is not None:
            return bool(hint)

        return self.name.lower() in {
            "controlstatus",
            "displayinventory",
            "screenshot",
            "snapshot",
            "scrape",
            "wait",
            "waitfor",
        }

    @property
    def destructive(self):
        hint = self.annotations.get("destructiveHint")

        if hint is not None:
            return bool(hint)

        # File changes, shell commands, process control and the registry
        # are the risky Windows-MCP tools. Other desktop actions are not
        # treated as destructive.
        return self.name.lower() in {
            "filesystem",
            "powershell",
            "process",
            "registry",
        }


class McpSessionThread:
    """A running MCP server session in one private event loop."""

    def __init__(self, config):
        self.config = config
        self._thread = None
        self._loop = None
        self._ready = threading.Event()
        self._session = None
        self._tools = ()
        self._error = None
        self._stop = None
        self._closed = False

    # ------------------------------------------------------------------

    def start(self, timeout=None):
        if self._thread is not None:
            return self

        self._thread = threading.Thread(
            target=self._run,
            name=f"mcp-{self.config.name}",
            daemon=True,
        )
        self._thread.start()

        wait_for = float(timeout or self.config.startup_timeout)

        if not self._ready.wait(wait_for):
            self.close()
            raise TimeoutError(
                f"The MCP server '{self.config.name}' did not start in "
                f"{wait_for:.0f} seconds."
            )

        if self._error is not None:
            raise RuntimeError(
                f"The MCP server '{self.config.name}' could not start: "
                f"{self._error}"
            )

        return self

    # ------------------------------------------------------------------

    def _run(self):
        try:
            asyncio.run(self._serve())
        except BaseException as error:  # noqa: BLE001 - reported to the host
            self._error = _clean_text(error, 500)
            self._ready.set()

    async def _serve(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        environment = dict(os.environ)
        environment.update(self.config.env)
        command = self.config.command

        # A desktop launch can have a shorter PATH than a terminal. uvx has
        # a known per-user location on Windows.
        if command == "uvx" and shutil.which(command) is None:
            fallback = Path.home() / ".local" / "bin" / (
                "uvx.exe" if os.name == "nt" else "uvx"
            )

            if fallback.exists():
                command = str(fallback)

        parameters = StdioServerParameters(
            command=command,
            args=list(self.config.args),
            env=environment,
            cwd=self.config.cwd or None,
        )

        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()

        async with stdio_client(parameters) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listed = await session.list_tools()
                self._session = session
                self._tools = tuple(listed.tools or ())
                self._ready.set()
                await self._stop.wait()

    # ------------------------------------------------------------------

    def list_tools(self):
        return self._tools

    def call_tool(self, name, arguments=None, timeout=None):
        if self._session is None or self._loop is None:
            raise RuntimeError("The MCP server is not connected.")

        future = asyncio.run_coroutine_threadsafe(
            self._session.call_tool(name, arguments or {}),
            self._loop,
        )

        wait_for = float(timeout or self.config.call_timeout)
        result = future.result(timeout=wait_for)
        return _result_payload(result)

    # ------------------------------------------------------------------

    def close(self):
        if self._closed:
            return

        self._closed = True

        if self._loop is not None and self._stop is not None:
            try:
                self._loop.call_soon_threadsafe(self._stop.set)
            except RuntimeError:
                pass

        if self._thread is not None:
            self._thread.join(timeout=5)


def _result_payload(result):
    """A CallToolResult as (message, data, is_error) for the executor."""

    is_error = bool(getattr(result, "is_error", False))
    parts = []

    for item in getattr(result, "content", None) or ():
        kind = getattr(item, "type", "")

        if kind == "text":
            parts.append(str(getattr(item, "text", "") or ""))
        else:
            try:
                parts.append(json.dumps(item.model_dump(), ensure_ascii=False))
            except Exception:
                parts.append(str(item))

    message = "\n".join(part for part in parts if part).strip()
    structured = getattr(result, "structured_content", None)

    if not message:
        if structured is not None:
            message = json.dumps(structured, ensure_ascii=False)
        else:
            message = "The MCP tool finished."

    data = {"result": structured}

    return message, data, is_error


class McpHost:
    """All configured MCP servers and their tools."""

    def __init__(self, servers=(), enabled=True):
        self.servers = tuple(servers or ())
        self.enabled = bool(enabled)
        self.sessions = {}
        self.tools = []
        self.errors = []
        self._started = False

    # ------------------------------------------------------------------

    def start(self):
        if self._started or not self.enabled:
            return self

        self._started = True

        for config in self.servers:
            session = McpSessionThread(config)

            try:
                session.start()
            except Exception as error:  # noqa: BLE001 - one server must not stop the app
                self.errors.append(f"{config.name}: {error}")
                continue

            self.sessions[config.name] = session

            for tool in session.list_tools():
                schema = getattr(tool, "input_schema", None) or {}
                annotations = getattr(tool, "annotations", None)
                annotation_data = {}

                if annotations is not None:
                    try:
                        annotation_data = annotations.model_dump(exclude_none=True)
                    except Exception:
                        annotation_data = {}

                self.tools.append(McpToolSpec(
                    server=config.name,
                    name=str(getattr(tool, "name", "") or ""),
                    description=str(getattr(tool, "description", "") or ""),
                    input_schema=dict(schema) if isinstance(schema, dict) else {},
                    annotations=annotation_data,
                ))

        return self

    # ------------------------------------------------------------------

    def call(self, server, tool, arguments=None):
        session = self.sessions.get(server)

        if session is None:
            raise RuntimeError(f"The MCP server '{server}' is not running.")

        message, _data, is_error = session.call_tool(tool, arguments)

        if is_error:
            raise RuntimeError(message or f"The MCP tool '{tool}' failed.")

        return message

    def close(self):
        for session in self.sessions.values():
            session.close()

        self.sessions.clear()
