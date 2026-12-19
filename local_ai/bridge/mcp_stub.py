"""A stdio MCP server that offers the caller's tools and never runs one.

The CLI lists the tools to its model; when the model calls one, the bridge reads the call from the CLI's event
stream and kills the process group before anything answers. tools/call is never answered here, and the stub
exits as soon as its stdin closes (its CLI is gone) or after a hard cap.
"""
import json
import sys
import threading
import os

threading.Timer(900, lambda: os._exit(0)).start()
with open(sys.argv[1]) as f:
    TOOLS = json.load(f)


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    if not isinstance(msg, dict):
        continue
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion", "2025-06-18")
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": version, "capabilities": {"tools": {}},
            "serverInfo": {"name": "adk", "version": "1"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        continue  # never answered: the bridge stops the CLI first
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
os._exit(0)
