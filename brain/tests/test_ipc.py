import io
import json
import threading

from brain.jarvis.ipc import Protocol


def test_ndjson_line_and_pong_id():
    output = io.StringIO()
    protocol = Protocol(output)
    protocol.send("pong", message_id="ping-1")

    line = json.loads(output.getvalue().strip())
    assert line == {"id": "ping-1", "type": "pong"}


def test_tool_result_correlates():
    protocol = Protocol(io.StringIO())
    slot = protocol.begin_tool("call-1")

    def answer():
        protocol.finish_tool("call-1", True, "ok", "")

    threading.Thread(target=answer).start()
    result = protocol.wait_tool(slot, 2)

    assert result["ok"] is True
    assert result["output"] == "ok"
