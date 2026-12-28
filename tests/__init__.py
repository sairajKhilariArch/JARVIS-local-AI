import os

# Tests must not start a real MCP server. A test that needs one injects it.
os.environ.setdefault("JARVIS_MCP_ENABLED", "0")
