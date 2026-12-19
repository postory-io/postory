"""The Antigravity CLI's PreToolUse hook: it decides every tool the model asks for, before it runs.

agy has no switch for "no tools", so the bridge writes this as its one global hook (``gemini.HOOKS``). It reads the
hook's JSON on stdin and prints ``{"decision": "allow"|"deny", ...}``; anything unexpected is a deny (a hook that
fails or prints nothing would let the tool run: agy fails open on a broken user hook).

The call's workspace (the payload's ``cwd``, a throwaway folder the bridge made) says what is allowed, by a file
the bridge wrote there:
- ``.postory-gate.json`` ``{"read": [...], "tools": [...]}``: ``read_file``/``view_file`` of exactly the listed
  paths (the photos of the request), and the listed tools by name (the image tool and its sub-agent plumbing for
  /image); every other tool is denied.
- no such file: everything is denied.
``finish`` (how agy hands in a ``--json-schema`` answer) is always allowed.
"""
import json
import os
import sys

GATE = ".postory-gate.json"
READERS = ("read_file", "view_file")
#: How agy hands in a structured answer (``--json-schema``): never an effect, always allowed.
ALWAYS = ("finish",)


def decide(payload):
    call = payload.get("toolCall") or {}
    name = call.get("name")
    cwd = payload.get("cwd")
    if name in ALWAYS:
        return True
    if not isinstance(name, str) or not isinstance(cwd, str) or not os.path.isabs(cwd):
        return False
    gate_path = os.path.join(cwd, GATE)
    if os.path.islink(gate_path) or not os.path.isfile(gate_path):
        return False
    with open(gate_path) as f:
        gate = json.load(f)
    if name in READERS:
        args = call.get("args") or {}
        path = args.get("Path") or args.get("AbsolutePath") or args.get("path")
        allowed = {os.path.realpath(p) for p in gate.get("read") or [] if isinstance(p, str)}
        return isinstance(path, str) and os.path.realpath(path) in allowed
    return name in (gate.get("tools") or [])


def main():
    try:
        ok = decide(json.loads(sys.stdin.read() or "{}"))
    except Exception:  # noqa: BLE001 — any failure is a deny, never a crash agy would read as allow
        ok = False
    sys.stdout.write(json.dumps({"decision": "allow" if ok else "deny",
                                 "reason": "" if ok else "Postory allows no tools here."}))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
