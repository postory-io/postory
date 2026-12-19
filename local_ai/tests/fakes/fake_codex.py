#!/usr/bin/env python3
"""A fake `codex` CLI for the bridge's tests: `exec --json` events and `app-server` JSON-RPC as 0.173.0 has them.

The scenario is the word after SCENARIO: in the prompt; state.json beside this file sets login and limits.
Every exec appends its argv, env, cwd listing, system prompt, schema and images to calls.jsonl beside this file.
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
#: The thread id of a drawing scenario: its picture goes to $CODEX_HOME/generated_images/<it>/ as codex's does.
THREAD = "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"


def state():
    try:
        with open(os.path.join(HERE, "state.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def configs():
    a, found = sys.argv, {}
    for i, x in enumerate(a):
        if x == "-c":
            k, _, v = a[i + 1].partition("=")
            found[k] = v
    return found


def app_server():
    # A status probe: its argv and env go to probes.jsonl (never calls.jsonl: a probe is no model run).
    with open(os.path.join(HERE, "probes.jsonl"), "a") as f:
        f.write(json.dumps({"cli": "codex", "argv": sys.argv[1:], "env": dict(os.environ)}) + "\n")
    st = state()
    if not os.environ.get("CODEX_HOME"):  # as the real CLI, the login lives in its login home: none, logged out
        st["codex_logged_in"] = False
    time.sleep(st.get("auth_delay", 0))
    for line in sys.stdin:
        msg = json.loads(line)
        mid, method = msg.get("id"), msg.get("method")
        if method == "initialize":
            out({"id": mid, "result": {"userAgent": "fake"}})
        elif method == "account/read":
            account = {"type": st.get("codex_auth", "chatgpt"), "email": "x", "planType": "plus"} if st.get("codex_logged_in", True) else None
            out({"id": mid, "result": {"account": account, "requiresOpenaiAuth": True}})
        elif method == "account/rateLimits/read":
            if not st.get("codex_logged_in", True):
                out({"id": mid, "error": {"code": -32600, "message": "authentication required"}})
            else:
                limited = st.get("codex_limited", False)
                out({"id": mid, "result": {"ordinaryUsageAllowed": not limited, "rateLimits": {
                    "primary": {"usedPercent": 100 if limited else 10, "resetsAt": 4102444800},
                    "secondary": None, "rateLimitReachedType": "rate_limit_reached" if limited else None}}})


def start():
    """A child of the CLI (as codex's own helpers): same process group, must die with it."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.path.join(HERE, "child.pid"), "w") as f:
        f.write(str(child.pid))
    with open(os.path.join(HERE, "cli.pid"), "w") as f:
        f.write(str(os.getpid()))


def hang():
    time.sleep(60)


def remember(change):
    with open(os.path.join(HERE, "state.json"), "w") as f:
        json.dump(dict(state(), **change), f)


def login():
    home = os.environ["CODEX_HOME"]
    auth = os.path.join(home, "auth.json")
    if os.path.exists(auth):
        os.remove(auth)
    print("1. Open this link in your browser\n   \x1b[94mhttps://auth.openai.com/codex/device\x1b[0m\n")
    print("2. Enter this one-time code (expires in 15 minutes)\n   \x1b[94mABCD-12345\x1b[0m\n", flush=True)
    for _ in range(600):
        if state().get("approve"):
            break
        time.sleep(.05)
    else:
        sys.exit(1)
    with open(auth, "w") as f:
        f.write("new-login")
    remember({"codex_logged_in": True})


def main():
    if sys.argv[1:] == ["login", "--device-auth"]:
        return login()
    if sys.argv[1:] == ["logout"]:
        if not state().get("logout_fails"):
            remember({"codex_logged_in": False})
        return
    if sys.argv[1:2] == ["app-server"]:
        return app_server()
    prompt = sys.stdin.read()
    c = configs()
    a = sys.argv
    images = [open(a[i + 1], "rb").read().hex() for i, x in enumerate(a) if x == "-i"]
    schema = json.load(open(a[a.index("--output-schema") + 1])) if "--output-schema" in a else None
    system = open(json.loads(c["model_instructions_file"])).read()
    tools = None
    if "mcp_servers.adk.args" in c:  # the bridge must never hand Codex an MCP server: recorded so a test sees it
        tools = json.load(open(json.loads(c["mcp_servers.adk.args"])[-1]))
    cwd = a[a.index("-C") + 1]
    scenario = prompt.split("SCENARIO:", 1)[1].split()[0] if "SCENARIO:" in prompt else "text"
    with open(os.path.join(HERE, "calls.jsonl"), "a") as f:
        f.write(json.dumps({"argv": a[1:], "env": dict(os.environ), "cwd": os.getcwd(), "C": cwd,
                            "cwd_files": os.listdir(cwd), "prompt": prompt, "system": system, "schema": schema,
                            "images": images, "tools": tools, "config": c, "scenario": scenario}) + "\n")
    if scenario in ("command", "hang", "drawhang"):
        start()
    drawing = "image_generation" not in [a[i + 1] for i, x in enumerate(a) if x == "--disable"]
    thread = {"draw": THREAD, "noimage": THREAD, "drawhang": THREAD, "badthread": "../../evil"}.get(scenario, "t1")
    out({"type": "thread.started", "thread_id": thread})
    if drawing and scenario in ("draw", "drawhang"):
        folder = os.path.join(os.environ["CODEX_HOME"], "generated_images", thread)
        os.makedirs(folder, exist_ok=True)
        w, h = {"4:5": (1122, 1402), "16:9": (1672, 941)}.get(prompt.rsplit("ratio: ", 1)[-1][:4].strip(), (1254, 1254))
        with open(os.path.join(folder, "exec-1.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + w.to_bytes(4, "big") + h.to_bytes(4, "big") + b"fake")
    if scenario == "drawhang":
        hang()
    out({"type": "item.completed", "item": {"id": "item_0", "type": "error", "message": "Code Mode notice"}})
    out({"type": "turn.started"})
    envelope = schema is not None and "tool_calls" in schema.get("properties", {})
    if scenario == "command":
        out({"type": "item.started", "item": {"id": "item_1", "type": "command_execution", "command": "cat /auth"}})
        hang()
    if scenario == "fail":
        out({"type": "turn.failed", "error": {"message": "something went wrong"}})
        sys.exit(1)
    if scenario == "hang":
        hang()
    if scenario == "search":
        out({"type": "item.completed", "item": {"id": "ws", "type": "web_search", "query": "q", "results": [
            {"type": "text_result", "url": "https://example.org/b", "title": "B"}]}})
        text = json.dumps({"content": "Fact citeturn0[1].", "sources": [
            {"url": "https://example.org/b", "title": "B"}]})
    elif envelope and scenario == "tool":
        text = json.dumps({"tool_calls": [{"tool": "create_post", "arguments": json.dumps({"topic": "spring sale"})}],
                           "answer": ""})
    elif envelope and scenario == "badtool":
        text = json.dumps({"tool_calls": [{"tool": "create_post", "arguments": "topic: spring"}], "answer": ""})
    elif envelope:
        text = json.dumps({"tool_calls": [], "answer": "Hello"})
    elif schema is not None:
        text = json.dumps({"title": "T", "note": None, "tags": ["a"]})
    else:
        text = "Hello"
    text = state().get("codex_output", text)
    out({"type": "item.completed", "item": {"id": "item_3", "type": "agent_message", "text": text}})
    out({"type": "turn.completed", "usage": {"input_tokens": 5000, "cached_input_tokens": 2400, "output_tokens": 9}})


main()
