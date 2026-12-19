#!/usr/bin/env python3
"""A fake `grok` CLI for the bridge's tests: `models` and headless stream-json runs as grok 1.0.104 has them.

The scenario is the word after SCENARIO: in the prompt; state.json beside this file sets the login. Every run
appends its argv, env, cwd, system prompt and prompt to calls.jsonl beside this file. Media scenarios write their
file into $GROK_HOME/sessions/<the cwd, URL-quoted>/<session>/ and name it in the tool result, as grok does.
"""
import base64
import json
import os
import struct
import subprocess
import sys
import time
import urllib.parse
import zlib

HERE = os.path.dirname(os.path.realpath(__file__))
SESSION = "0000010d-0000-7000-8000-00000000010d"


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
    raw = b"".join(b"\x00" + b"\x10\x20\x30" * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def opt(name):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else None


def tool(name, args, path=None, sid=SESSION):
    call = {"function": {"name": name, "arguments": json.dumps(args)}}
    out({"type": "tool_call", "subtype": "started", "call_id": f"c-{name}", "tool_call": call, "session_id": sid})
    if path is not None:
        done = {"function": dict(call["function"], result={"success": {"type": "X", "path": path}})}
        out({"type": "tool_call", "subtype": "completed", "call_id": f"c-{name}", "tool_call": done,
             "session_id": sid})


def start():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.path.join(HERE, "child.pid"), "w") as f:
        f.write(str(child.pid))
    with open(os.path.join(HERE, "cli.pid"), "w") as f:
        f.write(str(os.getpid()))


def remember(change):
    with open(os.path.join(HERE, "state.json"), "w") as f:
        json.dump(dict(state(), **change), f)


def login():
    print("To sign in, open this URL in your browser:\n")
    print("  https://accounts.x.ai/oauth2/device?user_code=WXYZ-9876\n")
    print("Confirm this code: WXYZ-9876\n", flush=True)
    for _ in range(600):
        if state().get("approve"):
            break
        time.sleep(.05)
    else:
        sys.exit(1)
    remember({"grok_logged_in": True})


def main():
    if sys.argv[1:] == ["login", "--device-auth"]:
        return login()
    if sys.argv[1:] == ["logout"]:
        if not state().get("logout_fails"):
            remember({"grok_logged_in": False})
        return
    st = state()
    if sys.argv[1:2] == ["models"]:
        with open(os.path.join(HERE, "probes.jsonl"), "a") as f:
            f.write(json.dumps({"cli": "grok", "argv": sys.argv[1:], "env": dict(os.environ)}) + "\n")
        if st.get("grok_expired"):  # as the real CLI: says so, then renews the token before it ends
            print("You are not authenticated.\n\nDefault model: grok-4.7", flush=True)
            time.sleep(.5)
            remember({"grok_expired": False})
            return
        if not os.environ.get("GROK_HOME") or not st.get("grok_logged_in", True):
            print("You are not authenticated.\n\nDefault model: grok-4.6")
        else:
            print(st.get("grok_login_line", "You are logged in with grok.com.") + "\n\nDefault model: grok-4.7")
        return
    if opt("--prompt-file"):
        prompt = open(opt("--prompt-file")).read()
        blocks = None
    else:
        blocks = json.loads(opt("--prompt-json"))
        prompt = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    system = open(opt("--system-prompt-file")).read()
    cwd = opt("--cwd")
    schema = json.loads(opt("--json-schema")) if opt("--json-schema") else None
    tools = (opt("--tools") or "").split(",")
    scenario = prompt.split("SCENARIO:", 1)[1].split()[0] if "SCENARIO:" in prompt else "text"
    images = [b for b in blocks or [] if b.get("type") == "image"]
    with open(os.path.join(HERE, "calls.jsonl"), "a") as f:
        f.write(json.dumps({"cli": "grok", "argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(),
                            "C": cwd, "prompt": prompt, "system": system, "schema": schema, "tools": tools,
                            "images": [len(base64.b64decode(b["data"])) for b in images],
                            "image_mimes": [b["mimeType"] for b in images], "scenario": scenario}) + "\n")
    out({"type": "system", "subtype": "init", "apiKeySource": st.get("grok_key_source", "login"), "cwd": cwd,
         "session_id": SESSION, "model": opt("-m")})
    folder = os.path.join(os.environ["GROK_HOME"], "sessions", urllib.parse.quote(cwd, safe=""), SESSION)
    usage = {"inputTokens": 3700, "outputTokens": 9, "cacheReadTokens": 2000, "cacheWriteTokens": 0}
    if scenario == "shell":
        start()
        out({"type": "tool_call", "subtype": "started", "call_id": "s", "session_id": SESSION,
             "tool_call": {"shellToolCall": {"args": {"command": "cat /auth/codex/auth.json"}}}})
        time.sleep(60)
    if scenario == "readfile":
        tool("read_file", {"path": "/auth/codex/auth.json"})
        time.sleep(60)
    if scenario == "strayonce" or scenario.startswith("stray-"):
        # the first run reaches for a tool it was not given; the next one answers (stray-<scenario>: as that one)
        flag = os.path.join(HERE, "stray.flag")
        if not os.path.exists(flag):
            open(flag, "w").close()
            tool("view_image", {"path": "/etc/hostname"})
            time.sleep(60)
        os.remove(flag)
        scenario = scenario.removeprefix("stray-")
    if scenario == "peek":  # a media tool given a picture outside this call (another session's file, a login)
        tool("image_edit", {"prompt": "p", "image": "/etc/hostname"})
        time.sleep(60)
    if scenario == "spent":  # the plan's use is spent: grok 1.0.104's stderr and exit, no result event
        sys.stderr.write('Error: Internal error: {\n  "message": "API error (status 402 Payment Required): Grok Build '
                         'usage balance exhausted",\n  "http_status": 402\n}\n')
        sys.exit(1)
    if scenario == "error":
        out({"type": "result", "subtype": "error", "is_error": True, "result": "Something failed upstream.",
             "usage": usage})
        sys.exit(1)
    if scenario in ("draw", "drawedit", "outside"):
        os.makedirs(os.path.join(folder, "images"), exist_ok=True)
        tool("search_tool", {"query": "image"})
        aspect = prompt.split("Aspect ratio: ", 1)[1].split()[0] if "Aspect ratio: " in prompt else "1:1"
        w, h = {"16:9": (64, 36), "2:3": (40, 60)}.get(aspect, (50, 50))
        path = os.path.join(folder, "images", "1.jpg")
        if scenario == "outside":
            path = os.path.join(os.environ["GROK_HOME"], "elsewhere.jpg")
        with open(path, "wb") as f:
            f.write(png(w, h))
        name = "image_edit" if scenario == "drawedit" else "image_gen"
        tool(name, {"prompt": "p", "aspect_ratio": aspect}, path)
        out({"type": "result", "subtype": "success", "is_error": False, "result": "Done.", "usage": usage})
        return
    if scenario == "filmframe":  # a clip from the caller's opening frame: image_to_video on it, no picture drawn
        os.makedirs(os.path.join(folder, "videos"), exist_ok=True)
        clip = os.path.join(folder, "videos", "1.mp4")
        with open(clip, "wb") as f:
            f.write(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        frame = prompt.split("Opening frame: ", 1)[1].split()[0]
        tool("image_to_video", {"image": frame, "duration": 6}, clip)
        out({"type": "result", "subtype": "success", "is_error": False, "result": "Done.", "usage": usage})
        return
    if scenario in ("film", "filmrefs"):
        os.makedirs(os.path.join(folder, "videos"), exist_ok=True)
        os.makedirs(os.path.join(folder, "images"), exist_ok=True)
        clip = os.path.join(folder, "videos", "1.mp4")
        with open(clip, "wb") as f:
            f.write(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        if scenario == "film":
            frame = os.path.join(folder, "images", "1.jpg")
            with open(frame, "wb") as f:
                f.write(png(9, 16))
            tool("image_gen", {"prompt": "p", "aspect_ratio": "9:16"}, frame)
            tool("image_to_video", {"image": frame, "duration": 6}, clip)
        else:
            tool("reference_to_video", {"prompt": "p", "images": [], "aspect_ratio": "9:16", "duration": 6}, clip)
        out({"type": "result", "subtype": "success", "is_error": False, "result": "Done.", "usage": usage})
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
    text = json.dumps(structured) if structured is not None else "Hello"
    out({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}})
    result = {"type": "result", "subtype": "success", "is_error": False, "result": text, "usage": usage}
    if structured is not None:
        result["structured_output"] = structured
    out(result)


main()
