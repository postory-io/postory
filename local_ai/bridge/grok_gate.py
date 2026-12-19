"""grok's PreToolUse hook (installed by grok.install_gate, ``failClosed``): every tool call is decided here, before it
runs, synchronously — the stream guard in grok.py sees a call only once it started.

Allowed: the tools the bridge ever gives grok, and for a media tool only pictures that are this call's own — a file
the bridge wrote for it (the call's work folder, the parent of its cwd) or one the call made in its own session
folder ($GROK_HOME/sessions/<the cwd, URL-quoted>). Any other tool, any URL or other path, any input it cannot read:
denied. The container holds every subscription's login, so nothing else may be read.
"""
import json
import os
import sys
import urllib.parse

#: Every tool the bridge gives grok (grok.CHAT_TOOLS, IMAGE_TOOLS, VIDEO_TOOLS, LOOKUP); each call's own --tools
#: narrows it further.
ALLOWED = {"todo_write", "image_gen", "image_edit", "image_to_video", "reference_to_video", "search_tool"}
#: The arguments of grok's media tools that name a picture it reads (1.0.104).
INPUT_KEYS = ("image", "images", "first_frame", "last_frame", "keyframes")


def _paths(args):
    out = []
    for key in INPUT_KEYS:
        value = args.get(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = item.get("image")
            if item is not None:
                out.append(item)
    return out


def decide(event, grok_home):
    """``(allowed, reason)`` for one PreToolUse event."""
    name = event.get("toolName")
    if name not in ALLOWED:
        return False, f"Postory does not allow the tool {str(name)[:40]}."
    args = event.get("toolInput")
    if not isinstance(args, dict) or event.get("toolInputTruncated"):
        return False, "The tool input could not be read."
    cwd = event.get("cwd")
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return False, "The call's folder is unknown."
    roots = [os.path.realpath(os.path.dirname(cwd))]
    if os.path.isabs(grok_home or ""):
        roots.append(os.path.realpath(os.path.join(grok_home, "sessions", urllib.parse.quote(cwd, safe=""))))
    for path in _paths(args):
        if not isinstance(path, str) or not os.path.isabs(path):
            return False, "Only this request's own pictures may be used."
        real = os.path.realpath(path)
        if not any(real.startswith(root + os.sep) for root in roots):
            return False, "Only this request's own pictures may be used."
    return True, ""


def main():
    try:
        event = json.loads(sys.stdin.readline())
        ok, reason = decide(event, os.environ.get("GROK_HOME") or "")
    except Exception:  # noqa: BLE001 - anything unreadable is denied
        ok, reason = False, "The tool call could not be checked."
    sys.stdout.write(json.dumps({"decision": "allow"} if ok else {"decision": "deny", "reason": reason}) + "\n")


if __name__ == "__main__":
    main()
