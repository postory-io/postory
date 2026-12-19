#!/usr/bin/env python3
"""A fake `agy` (Antigravity CLI) for the bridge's tests: `usage` and stream-json print runs as agy 1.5.25 has them.

The scenario is the word after SCENARIO: in the user turn; state.json beside this file sets login and limits.
Every run appends its argv, env, cwd, turn text, schema and the workspace gate to calls.jsonl beside this file.
Scenario ``gate`` asks the installed PreToolUse hook (``$HOME/.gemini/config/hooks.json``) about a set of tool
calls, as agy does before each tool, and records each decision.
"""
import json
import os
import struct
import subprocess
import sys
import time
import zlib

HERE = os.path.dirname(os.path.realpath(__file__))
CONV = "0000010b-0000-4000-8000-00000000010b"
SUB = "0000010c-0000-4000-8000-00000000010c"


def state():
    try:
        with open(os.path.join(HERE, "state.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def png(w, h):
    raw = b"".join(b"\x00" + b"\x30\x20\x10" * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def opt(name):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else None


def ask_hook(name, args):
    """What the installed hook decides for one tool call (agy fails open: no or bad output is an allow)."""
    path = os.path.join(os.environ["HOME"], ".gemini", "config", "hooks.json")
    hooks = json.load(open(path))
    payload = {"cwd": os.getcwd(), "hookEventName": "PreToolUse", "toolCall": {"name": name, "args": args},
               "conversationId": CONV, "workspacePaths": [os.getcwd()]}
    decisions = []
    for spec in hooks.values():
        for group in spec.get("PreToolUse") or []:
            for h in group.get("hooks") or []:
                run = subprocess.run(h["command"], shell=True, input=json.dumps(payload), capture_output=True,
                                     text=True, cwd=os.path.dirname(path))
                try:
                    decisions.append(json.loads(run.stdout).get("decision"))
                except ValueError:
                    decisions.append("allow")  # agy fails open on a broken user hook
    return "deny" if "deny" in decisions else "allow"


def remember(change):
    with open(os.path.join(HERE, "state.json"), "w") as f:
        json.dump(dict(state(), **change), f)


def login():
    token = os.path.join(os.environ["LOCAL_AI_GEMINI_HOME"], ".gemini", "antigravity-cli", "antigravity-oauth-token")
    if os.path.exists(token):
        print("> ", flush=True)  # signed in: no menu
        time.sleep(30)
        return
    print("Select login method:\n 1. Google OAuth", flush=True)
    sys.stdin.readline()
    link = "https://accounts.google.com/o/oauth2/auth?client_id=fake&state=s"
    print(f"Visit \x1b]8;id=1;{link}\x07this page\x1b]8;;\x07 and enter the authorization code:", flush=True)
    if sys.stdin.readline().strip() == "good-code":
        os.makedirs(os.path.dirname(token), exist_ok=True)
        with open(token, "w") as f:
            f.write("new-token")
        remember({"gemini_logged_in": True})
    else:
        print("Got an error: token exchange failed", flush=True)
    time.sleep(30)


def main():
    if not sys.argv[1:]:
        return login()
    st = state()
    logged_in = st.get("gemini_logged_in", True) and os.environ.get("HOME") == os.environ.get("LOCAL_AI_GEMINI_HOME")
    if st.get("gemini_reads_token"):  # as the real CLI: signed in while its token file is there
        logged_in = os.path.exists(os.path.join(os.environ.get("HOME", ""), ".gemini", "antigravity-cli",
                                                "antigravity-oauth-token"))
    if sys.argv[1:2] == ["usage"]:
        with open(os.path.join(HERE, "probes.jsonl"), "a") as f:
            f.write(json.dumps({"cli": "gemini", "argv": sys.argv[1:], "env": dict(os.environ)}) + "\n")
        if not logged_in:
            print("Error: Please sign in to view account usage. Launch the CLI without arguments to sign in.")
            sys.exit(1)
        left = "0%" if st.get("gemini_limited") else "86%"
        print(f"Gemini Models\tWeekly Limit Remaining\t{left}\t2099-01-01T00:00:00Z")
        return
    line = json.loads(sys.stdin.readline())
    assert line["event"] == "user", line
    text = "".join(b["text"] for b in line["message"]["content"] if b["type"] == "text")
    schema = None
    if opt("--json-schema"):
        schema = json.load(open(opt("--json-schema")))
    gate_path = os.path.join(os.getcwd(), ".postory-gate.json")
    gate = json.load(open(gate_path)) if os.path.exists(gate_path) else None
    scenario = text.split("SCENARIO:", 1)[1].split()[0] if "SCENARIO:" in text else "text"
    record = {"cli": "gemini", "argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(), "text": text,
              "schema": schema, "gate": gate, "cwd_files": sorted(os.listdir(os.getcwd())), "scenario": scenario}
    if scenario == "gate":
        photo = next((p for p in (gate or {}).get("read") or []), None)
        record["decisions"] = {
            "read_photo": ask_hook("read_file", {"Path": photo}) if photo else None,
            "read_other": ask_hook("read_file", {"Path": "/auth/codex/auth.json"}),
            "run_command": ask_hook("run_command", {"CommandLine": "cat /auth/codex/auth.json"}),
            "generate_image": ask_hook("generate_image", {"Prompt": "p"}),
            "finish": ask_hook("finish", {}),
        }
    with open(os.path.join(HERE, "calls.jsonl"), "a") as f:
        f.write(json.dumps(record) + "\n")
    out({"event": "init", "conversation_id": CONV, "init": {"model": opt("--model"), "cwd": os.getcwd()}})
    usage = {"input_tokens": 2200, "output_tokens": 9, "thinking_tokens": 5, "cache_read_tokens": 9600}
    refuse = st.get("gemini_refuse") or {}
    if refuse.get(opt("--model"), 0) > 0:  # as agy 1.5.25 on 12-11: a model Google's list left out, no turn run
        remember({"gemini_refuse": dict(refuse, **{opt("--model"): refuse[opt("--model")] - 1})})
        out({"event": "result", "result": {"conversation_id": CONV, "status": "ERROR", "response": "",
                                           "error": "NOT_FOUND (code 404): Requested entity was not found.",
                                           "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0,
                                                     "cache_read_tokens": 0, "total_tokens": 0},
                                           "finished_reason": "error"}})
        sys.exit(3)
    if not logged_in:
        out({"event": "result", "result": {"conversation_id": CONV, "status": "ERROR", "error": "not signed in",
                                           "usage": usage}})
        sys.exit(1)
    if scenario == "error":
        out({"event": "result", "result": {"conversation_id": CONV, "status": "ERROR", "error": "upstream 500",
                                           "usage": usage}})
        sys.exit(1)
    brain = os.path.join(os.environ["HOME"], ".gemini", "antigravity-cli", "brain")
    os.makedirs(os.path.join(brain, CONV, ".system_generated", "logs"), exist_ok=True)
    if scenario in ("draw", "nodraw"):  # a sub-agent's folder appears with the event that names it, as in agy
        os.makedirs(os.path.join(brain, SUB, ".system_generated", "logs"), exist_ok=True)
        out({"event": "step_update", "step_update": {"conversation_id": CONV, "step_type": "subagent",
                                                     "subagent_info": {"subagents": [{"conversation_id": SUB}]}}})
        if scenario == "draw":
            aspect = text.split("Aspect ratio: ", 1)[1].split()[0] if "Aspect ratio: " in text else "1:1"
            w, h = {"16:9": (64, 36), "3:4": (30, 40)}.get(aspect, (50, 50))
            with open(os.path.join(brain, SUB, "red-apple.png"), "wb") as f:
                f.write(png(w, h))
        out({"event": "result", "result": {"conversation_id": CONV, "status": "SUCCESS", "response": "Done.\n",
                                           "usage": usage}})
        return
    envelope = schema is not None and "tool_calls" in schema.get("properties", {})
    structured = None
    if envelope and scenario == "tool":
        structured = {"tool_calls": [{"tool": "create_post", "arguments": json.dumps({"topic": "spring sale"})}],
                      "answer": ""}
    elif envelope:
        structured = {"tool_calls": [], "answer": "Hello"}
    elif schema is not None:
        structured = {"title": "T", "note": None, "tags": ["a"]}
    result = {"conversation_id": CONV, "status": "SUCCESS", "usage": usage,
              "response": (json.dumps(structured) * 2 if structured is not None else "Hello") + "\n"}
    if structured is not None:
        result["structured_output"] = structured
    out({"event": "result", "result": result})


main()
