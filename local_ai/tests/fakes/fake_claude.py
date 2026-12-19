#!/usr/bin/env python3
"""A fake `claude` CLI for the bridge's tests: speaks the stream-json shapes `claude -p` 2.1.334 emits.

The scenario is the word after SCENARIO: in the prompt; state.json beside this file sets the login.
Every run appends its argv, env and cwd listing to calls.jsonl beside this file.
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))


def state():
    try:
        with open(os.path.join(HERE, "state.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def record(extra):
    with open(os.path.join(HERE, "calls.jsonl"), "a") as f:
        f.write(json.dumps(dict({"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(),
                                 "cwd_files": os.listdir(os.getcwd()), "pid": os.getpid(),
                                 "pgid": os.getpgid(0)}, **extra)) + "\n")


def probe():
    """A status probe: its argv and env go to probes.jsonl (never calls.jsonl: a probe is no model run)."""
    with open(os.path.join(HERE, "probes.jsonl"), "a") as f:
        f.write(json.dumps({"cli": "claude", "argv": sys.argv[1:], "env": dict(os.environ)}) + "\n")


def start():
    """Stands for the MCP stub, started with the CLI: same process group, must die with it."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.path.join(HERE, "child.pid"), "w") as f:
        f.write(str(child.pid))
    with open(os.path.join(HERE, "cli.pid"), "w") as f:
        f.write(str(os.getpid()))


def hang():
    time.sleep(60)


def arg(name):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else None


def usage():
    return {"input_tokens": 3, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 500, "output_tokens": 7}


def remember(change):
    with open(os.path.join(HERE, "state.json"), "w") as f:
        json.dump(dict(state(), **change), f)


def login():
    print("Opening browser to sign in...\n\x1b[2mIf the browser didn't open, visit:\x1b[0m")
    print("https://claude.ai/oauth/authorize?code=true&state=fake-state")
    sys.stdout.write("Paste code here if prompted > ")
    sys.stdout.flush()
    if sys.stdin.readline().strip() != "good-code":
        print("Couldn't log in: That code wasn't accepted.")
        sys.exit(1)
    remember({"claude_logged_in": True})
    print("Login successful.")


def main():
    if sys.argv[1:] == ["auth", "login", "--claudeai"]:
        return login()
    if sys.argv[1:] == ["auth", "logout"]:
        if not state().get("logout_fails"):
            remember({"claude_logged_in": False})
        return
    if sys.argv[1:3] == ["auth", "status"]:
        probe()
        # As the real CLI, the login lives in its login home: a run the bridge gave none reads logged out.
        logged = state().get("claude_logged_in", True) if os.environ.get("CLAUDE_CONFIG_DIR") else False
        time.sleep(state().get("auth_delay", 0))
        out({"loggedIn": logged, "authMethod": state().get("claude_auth", "claude.ai" if logged else "none"),
             "apiProvider": state().get("claude_api", "firstParty")})
        sys.exit(0 if logged else 1)
    line = sys.stdin.readline()
    msg = json.loads(line) if line.strip() else {}
    content = (msg.get("message") or {}).get("content") or []
    text = " ".join(b.get("text", "") for b in content if b.get("type") == "text")
    scenario = text.split("SCENARIO:", 1)[1].split()[0] if "SCENARIO:" in text else "text"
    system = open(arg("--system-prompt-file")).read() if arg("--system-prompt-file") else None
    mcp = json.load(open(arg("--mcp-config"))) if arg("--mcp-config") else None
    tools = None
    if mcp:
        server = mcp["mcpServers"]["adk"]
        tools = json.load(open(server["args"][-1]))
    record({"scenario": scenario, "content": content, "system": system, "mcp": mcp, "tools": tools})
    model = arg("--model")
    if scenario in ("tool", "longtool", "hang", "slow", "flood"):
        start()
    out({"type": "system", "subtype": "init", "tools": [], "model": model})
    if scenario == "logged_out":
        out({"type": "assistant", "message": {"content": [{"type": "text", "text": "Not logged in"}]},
             "error": "authentication_failed"})
        out({"type": "result", "is_error": True, "api_error": "no_credential", "result": "Not logged in"})
        sys.exit(1)
    if scenario == "limit":
        out({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 4102444800,
                                                             "rateLimitType": "five_hour"}})
        out({"type": "assistant", "message": {"content": [{"type": "text", "text": "limit"}]}, "error": "rate_limit"})
        out({"type": "result", "is_error": True, "result": "limit"})
        sys.exit(1)
    if scenario == "hang":
        hang()
    if scenario == "flood":
        out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "x" * (8 * 1024 * 1024)}}})
        hang()
    if scenario == "longtool":
        for i, tool in enumerate(tools):
            out({"type": "stream_event", "event": {"type": "content_block_start", "index": i,
                "content_block": {"type": "tool_use", "id": "long_" + str(i),
                                  "name": "mcp__adk__" + tool["name"]}}})
            out({"type": "stream_event", "event": {"type": "content_block_delta", "index": i,
                 "delta": {"type": "input_json_delta", "partial_json": '{"x": null}'}}})
            out({"type": "stream_event", "event": {"type": "content_block_stop", "index": i}})
        out({"type": "stream_event", "event": {"type": "message_stop"}})
        hang()
    if scenario == "slow":
        out({"type": "stream_event", "event": {"type": "message_start", "message": {"model": model, "usage": usage()}}})
        out({"type": "stream_event", "event": {"type": "content_block_start", "index": 0,
                                               "content_block": {"type": "text", "text": ""}}})
        for _ in range(300):
            out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                   "delta": {"type": "text_delta", "text": "x"}}})
            time.sleep(0.2)
        sys.exit(0)
    out({"type": "stream_event", "event": {"type": "message_start", "message": {"model": model, "usage": usage()}}})
    if scenario == "tool":
        out({"type": "stream_event", "event": {"type": "content_block_start", "index": 0,
                                               "content_block": {"type": "text", "text": ""}}})
        out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                               "delta": {"type": "text_delta", "text": "On it."}}})
        out({"type": "stream_event", "event": {"type": "content_block_stop", "index": 0}})
        for i, (tid, name, args) in enumerate([("toolu_1", "create_post", '{"topic": "spring'),
                                                ("toolu_2", "list_scheduled", '{"days": 7}')], start=1):
            out({"type": "stream_event", "event": {"type": "content_block_start", "index": i, "content_block": {
                "type": "tool_use", "id": tid, "name": "mcp__adk__" + name, "input": {}}}})
            if name == "create_post":
                out({"type": "stream_event", "event": {"type": "content_block_delta", "index": i, "delta": {
                    "type": "input_json_delta", "partial_json": args}}})
                args = ' sale"}'
            out({"type": "stream_event", "event": {"type": "content_block_delta", "index": i, "delta": {
                "type": "input_json_delta", "partial_json": args}}})
            out({"type": "stream_event", "event": {"type": "content_block_stop", "index": i}})
        out({"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
                                               "usage": {"output_tokens": 30}}})
        out({"type": "stream_event", "event": {"type": "message_stop"}})
        hang()
    answer = {"echo": json.dumps(content), "search": "Facts [1]."}.get(scenario, "Hello")
    out({"type": "stream_event", "event": {"type": "content_block_start", "index": 0,
                                           "content_block": {"type": "text", "text": ""}}})
    for piece in (answer[:2], answer[2:]):
        out({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                               "delta": {"type": "text_delta", "text": piece}}})
    out({"type": "stream_event", "event": {"type": "content_block_stop", "index": 0}})
    out({"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                                           "usage": {"output_tokens": 7}}})
    out({"type": "stream_event", "event": {"type": "message_stop"}})
    out({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": 4102444800}})
    if scenario == "search":
        out({"type": "user", "tool_use_result": {"results": [{"content": [
            {"url": "https://example.com/a", "title": "A"}]}]}})
    result = {"type": "result", "is_error": False, "result": answer, "usage": usage()}
    if arg("--json-schema"):
        schema = json.loads(arg("--json-schema"))
        if schema.get("type") == "null":
            result["structured_output"] = None
        elif "sources" in schema.get("properties", {}):
            result["structured_output"] = {"content": "Facts [1].", "sources": [
                {"url": "https://example.com/a", "title": "A"}, {"url": "javascript:alert(1)", "title": "bad"}]}
        else:
            result["structured_output"] = {"title": "T"}
    out(result)


main()
