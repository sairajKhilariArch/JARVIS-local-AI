# MCP tools

JARVIS can use MCP (Model Context Protocol) servers as its hands. Each
server is a local program. JARVIS starts the server, lists its tools, and
gives the model the real tool names and input schemas. The existing tool
executor still checks every name and argument.

MCP is on by default in the desktop app. The tests turn it off, because a
test must not start a real server.

## Turn it off

```powershell
$env:JARVIS_MCP_ENABLED = "0"
python -m app.main
```

The default server is Windows-MCP:

```text
uvx windows-mcp serve
```

The first start can take a minute while `uvx` downloads the package. Later
starts use the cached package.

The server list is in `config/mcp_servers.json`. Set
`JARVIS_MCP_SERVERS` to a JSON object with a `servers` list to use another
list. Every server needs a `name` and a `command`. `args`, `env`, `cwd`,
`startup_timeout` and `call_timeout` are optional.

Example:

```json
{
  "servers": [
    {
      "name": "windows",
      "command": "uvx",
      "args": ["windows-mcp", "serve"],
      "env": {"ANONYMIZED_TELEMETRY": "false"}
    }
  ]
}
```

## Safety

- A command is run directly, never through a shell.
- The model cannot add an argument that the MCP schema does not allow.
- File, PowerShell, process and registry tools ask for `confirm` before
  they run. Set `MCP_CONFIRM_ALL_TOOLS = True` to ask for every changing
  tool.
- Read-only tools such as screenshots and display information run without
  a confirmation.
- When MCP is active, the old app, browser, folder and file parsers no
  longer answer those requests. The model chooses an MCP tool instead.

## Status

If a server does not start, JARVIS reports the error in the tool result and
continues with the local tools. Check the server command first:

```powershell
uvx windows-mcp --help
```
