"""Small JSON-RPC peer for comparing direct and proxied message streams."""

import json
import sys
from pathlib import Path

fixture = (Path(__file__).parents[1] / "fixtures/pytest/two_failures.txt").read_text()


def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


held = None
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    params = message.get("params", {})
    request_id = message.get("id")
    if method == "initialize":
        send(
            id=request_id,
            result={
                "protocolVersion": "2025-03-26",
                "serverInfo": {"name": "upstream", "version": "1"},
                "capabilities": {
                    "tools": {"listChanged": True},
                    "resources": {"subscribe": True},
                    "prompts": {},
                },
            },
        )
    elif method == "tools/call":
        if params["name"] == "slow":
            held = request_id
            send(method="notifications/progress", params={"progressToken": "token", "progress": 1})
        else:
            send(
                id=request_id,
                result={
                    "isError": True,
                    "structuredContent": {"failed": 2},
                    "_meta": {"request": "fast"},
                    "content": [
                        {
                            "type": "text",
                            "text": fixture,
                            "annotations": {"audience": ["assistant"]},
                        },
                        {"type": "image", "data": "AA==", "mimeType": "image/png"},
                    ],
                },
            )
            if held is not None:
                send(id=held, result={"content": [{"type": "text", "text": "ok"}]})
    elif method == "resources/subscribe":
        send(id=request_id, result={})
        send(method="notifications/resources/updated", params=params)
        send(id=88, method="roots/list", params={})
    elif method == "notifications/cancelled":
        send(id=params["requestId"], error={"code": -32800, "message": "cancelled"})
    elif method == "bad":
        send(id=request_id, error={"code": -32601, "message": "not found"})
    elif method is None:
        send(method="notifications/message", params={"level": "info", "data": message["result"]})
    elif method == "wait":
        continue
    else:
        send(id=request_id, result={"echo": params, "method": method, "nextCursor": "page2"})
