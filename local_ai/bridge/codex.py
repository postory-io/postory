"""Codex (`codex exec`) as a model: every side-effect feature off; the caller's tools as a JSON answer envelope."""
import json
import os
import re
import time
import uuid

from .common import (IMAGE_TYPES, BridgeError, ClientGone, Drawn, NotStrict, Process, Timeout, WorkDir, clean_env,
                     drop_null_optionals, parse_json_text, strict_schema, transcript, with_environment,
                     require_subscription, schema_validator)
from .claude import SEARCH_SCHEMA, SEARCH_SYSTEM
from .providers import Signin, Spec


def _settings(e):
    return {
        # Where codex keeps its login and writes a drawn picture (generated_images/<thread id>/); /image reads it.
        "codex_home": e.get("CODEX_HOME") or os.environ.get("CODEX_HOME")
        or os.path.join(os.path.expanduser("~"), ".codex"),
        # Reasoning effort when a request names none (Claude then keeps the model's own default).
        "codex_effort": {t: e.get(f"LOCAL_AI_CODEX_EFFORT_{t.upper()}", d)
                         for t, d in (("writing", "medium"), ("chat", "medium"), ("fast", "low"))},
    }


SPEC = Spec(
    name="codex", display="Codex (ChatGPT)",
    signin=Signin(("login", "--device-auth"), host="auth.openai.com", shows_code=True,
                  keeps=("auth.json",), home="CODEX_HOME",
                  logout=("logout",)),
    models={"writing": "gpt-6.2-sol", "chat": "gpt-6.2-sol", "fast": "gpt-6-luna"},
    # The app's ChatGPT 6.3 Astra row: Astra runs its chat and its writing; the fast tier stays Luna's.
    # GPT-6.3 Astra: codex 0.173.0 is refused ("model is not supported"), 0.177.1 lists it.
    writers={"astra": "gpt-6.3-astra"},
    capabilities=frozenset({"chat", "search", "image"}),
    # The shapes codex was seen to honour when asked in words (2026-12-03: 1:1 1254x1254, 4:5 1122x1402,
    # 16:9 1672x941); the first is the default.
    image_aspects=("1:1", "4:5", "16:9"),
    # Measured 2026-12-02 on one-line calls in the container: codex 0.173.0 adds ~4,745 tokens with OFF off.
    overhead=4745,
    reads_limits=True,  # its app-server reads the account's rate limits
    auth_env={"CODEX_HOME": "/auth/codex"},
    settings=_settings,
)

# Features that give the model a shell, files, a browser, sub-agents, apps, memory or images: all off. Code mode
# stays on only for /search: in codex 0.173 web search is reached through it, and its JavaScript has no require,
# process, fetch or import (canary probe 2026-12-02: a file outside the cwd could not be read). /generate turns it
# off too: the caller's tools are no codex tools there (see TOOLS_FORMAT).
OFF = ("shell_tool", "unified_exec", "apps", "plugins", "remote_plugin", "browser_use", "browser_use_external",
       "browser_use_full_cdp_access", "computer_use", "in_app_browser", "image_generation", "multi_agent",
       "multi_agent_v2", "goals", "memories", "hooks", "view_image", "skill_search", "tool_suggest", "sleep_tool",
       "skill_mcp_dependency_install", "workspace_dependencies", "in_app_local_automation")
CODE_MODE = ("code_mode_host", "code_mode")

# The caller's tools reach Codex as text plus a strict answer envelope, never as MCP tools: code mode turns an MCP
# schema into a code declaration that loses nested unions and their field names (a Postory Home chat, 12-02: the
# create action came back with `type` for `kind` and its network words dropped), and a strict envelope keeps every
# schema whole in the prompt.
TOOLS_FORMAT = """# Tools

Postory offers you these tools. Each is given as its name, what it does, and the JSON Schema its arguments must \
match: use its exact field names, nesting, required fields and allowed values.

{tools}

# Answer format

Every answer is one JSON object with two fields:
- `tool_calls`: the tools you call now, in order, each as `tool` (its name) and `arguments` (one JSON object written \
as a string, valid against that tool's schema). Postory runs them and gives you their results in the next turn. \
An empty list when you call none.
- `answer`: your reply to the user, as Postory's instructions above ask for it; an empty string when you only call \
tools.
A tool result in the conversation is real and final: use it, and never call the same tool again with the same \
arguments."""


def _toml(value):
    return json.dumps(value)  # a JSON string or list is valid TOML for these values


def check(settings, call=None):
    """Read structured account and limit facts without a model turn; bounded by the request budget."""
    deadline = min(time.monotonic() + 15, call.deadline) if call else time.monotonic() + 15
    proc = None
    answers = {}
    try:
        proc = Process([settings.bins["codex"], "app-server"], clean_env(spec=SPEC), None, stdin=None,
                       deadline=deadline, client_gone=call.client_gone if call else None)

        def send(msg):
            proc.p.stdin.write((json.dumps(msg) + "\n").encode())
            proc.p.stdin.flush()

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"clientInfo": {"name": "postory-ai-bridge", "version": "1"}}})
        for msg in proc.events():
            if msg.get("id") == 1:
                send({"jsonrpc": "2.0", "method": "initialized"})
                send({"jsonrpc": "2.0", "id": 2, "method": "account/read", "params": {}})
                send({"jsonrpc": "2.0", "id": 3, "method": "account/rateLimits/read", "params": None})
            elif msg.get("id") in (2, 3):
                answers[msg["id"]] = msg
                if 2 in answers and 3 in answers:
                    break
    except (Timeout, BridgeError, BrokenPipeError, OSError):
        return "unavailable", None, "codex app-server did not answer."
    finally:
        if proc:
            proc.kill()
            proc.close()
            proc.p.stdin.close()

    if 2 not in answers:
        return "unavailable", None, "codex app-server did not answer."
    account = (answers[2].get("result") or {}).get("account")
    if not account:
        return "logged_out", None, "Not logged in."
    if account.get("type") != "chatgpt":
        return "logged_out", None, "Logged in without ChatGPT: log in with your ChatGPT account."
    limits = (answers.get(3) or {}).get("result") or {}
    snap = limits.get("rateLimits") or {}
    if limits.get("ordinaryUsageAllowed") is False or snap.get("rateLimitReachedType"):
        windows = [w for w in (snap.get("primary"), snap.get("secondary")) if isinstance(w, dict)]
        full = [w.get("resetsAt") for w in windows if (w.get("usedPercent") or 0) >= 100 and w.get("resetsAt")]
        resets = max(full) if full else max([w.get("resetsAt") or 0 for w in windows] or [0]) or None
        return "limited", resets, "The Codex subscription's usage limit is reached.", _who(account)
    return "ready", None, None, _who(account)


def _who(account):
    return {"email": account.get("email"), "plan": None}  # its plan ids ("prolite") are no names for people


def _argv(settings, req_model, effort, sysfile, work, *, schema_file=None, images=(), search=False, draw=False):
    argv = [settings.bins["codex"], "exec", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "--ephemeral", "-s", "read-only", "--json", "-m", req_model, "-C", work.cwd]
    for img in images:
        argv += ["-i", img]
    argv += ["-c", f"model_reasoning_effort={_toml(effort)}",
             "-c", f"web_search={_toml('live' if search else 'disabled')}",
             "-c", f"model_instructions_file={_toml(sysfile)}",
             "-c", "include_permissions_instructions=false", "-c", "include_apps_instructions=false",
             "-c", "include_environment_context=false", "-c", "include_collaboration_mode_instructions=false",
             "-c", "project_doc_max_bytes=0", "-c", 'approval_policy="never"',
             "-c", "check_for_update_on_startup=false", "-c", 'forced_login_method="chatgpt"']
    # /image alone leaves image_generation on (codex's own image tool); every other feature stays off.
    for feature in OFF + (() if search or (draw and IMAGE_CODE_MODE) else CODE_MODE):
        if not (draw and feature == "image_generation"):
            argv += ["--disable", feature]
    if schema_file:
        argv += ["--output-schema", schema_file]
    return argv + ["-"]


def _urls(node, out):
    if isinstance(node, dict):
        if isinstance(node.get("url"), str) and node["url"].startswith(("http://", "https://")):
            out.append({"url": node["url"], "title": node.get("title") or ""})
        for v in node.values():
            _urls(v, out)
    elif isinstance(node, list):
        for v in node:
            _urls(v, out)


class _Run:
    def __init__(self):
        self.texts, self.sources = [], []
        self.searched = False
        self.usage = None
        self.failed = None
        self.completed = False
        self.thread = None


def _run(settings, call, argv, prompt, work, r=None, env=None):
    r = r if r is not None else _Run()
    proc = Process(argv, clean_env({"TMPDIR": work.tmp, **(env or {})}, SPEC), work.cwd, prompt.encode(), call.deadline,
                   call.client_gone)
    try:
        for e in proc.events():
            kind = e.get("type")
            item = e.get("item") or {}
            if kind == "thread.started" and isinstance(e.get("thread_id"), str):
                r.thread = e["thread_id"]
            if kind == "item.started" and item.get("type") in ("command_execution", "file_change"):
                proc.kill()  # never expected with the shell and patch tools off: stop before it runs
                r.failed = "Codex tried to run a command."
                break
            elif kind == "item.completed" and item.get("type") == "agent_message":
                r.texts.append(item.get("text") or "")
            elif kind == "item.completed" and item.get("type") == "web_search":
                r.searched = True
                _urls(item, r.sources)
            elif kind == "turn.completed":
                r.usage = e.get("usage") or {}
                r.completed = True
            elif kind == "turn.failed":
                r.failed = ((e.get("error") or {}).get("message") or "Codex failed.")
            elif kind == "error":
                r.failed = e.get("message") or "Codex failed."
    except Timeout:
        raise BridgeError("failed", f"Codex did not finish within {call.timeout:g} s.")
    except ClientGone:
        raise
    finally:
        proc.close()
    return r


def _fail(settings, board, r, call):
    """Tell a failed run apart by a fresh account and limit read (cached, so /status shows it too)."""
    st = board.get("codex", fresh=True, call=call)
    if st["state"] == "logged_out":
        return BridgeError("logged_out", "Codex is not logged in.")
    if st["state"] == "limited":
        return BridgeError("limited", "The Codex subscription's usage limit is reached.", st["resets_at"])
    if st["state"] == "unavailable":
        return BridgeError("unavailable", "The Codex CLI does not answer.")
    return BridgeError("failed", (r.failed or "Codex gave no answer.")[:300])


def _clean(text):
    """Drop codex's private-use citation markup (U+E200 ... U+E201) from an answer."""
    return re.sub("\ue200[^\ue201]*\ue201", "", text or "").strip()


def _usage(settings, r):
    u = r.usage or {}
    return {"input_tokens": u.get("input_tokens") or 0, "output_tokens": u.get("output_tokens") or 0,
            "cached_input_tokens": u.get("cached_input_tokens") or 0,
            "overhead_tokens": settings.overhead["codex"]}


def _prompt(messages):
    pieces = transcript(messages, image_marker=lambda n: f"[image {n}, attached]")
    text = "".join(v for k, v in pieces if k == "text")
    images = [v for k, v in pieces if k == "image"]
    return text, images


def _envelope(tools, output_schema):
    """The system prompt's tools section and the strict schema of an answer that may call them."""
    listed = "\n\n".join(f"## {t['name']}\n{t['description'].strip()}\nArguments schema: "
                         + json.dumps(t["input_schema"], ensure_ascii=False, separators=(",", ":")) for t in tools)
    section = TOOLS_FORMAT.format(tools=listed)
    if output_schema is not None:
        section += ("\nWhen you answer without tool calls, `answer` is one JSON object, written as a string, valid "
                    "against this JSON Schema:\n" + json.dumps(output_schema, ensure_ascii=False))
    schema = {"type": "object", "additionalProperties": False, "required": ["tool_calls", "answer"],
              "properties": {
                  "tool_calls": {"type": "array", "items": {
                      "type": "object", "additionalProperties": False, "required": ["tool", "arguments"],
                      "properties": {"tool": {"type": "string", "enum": [t["name"] for t in tools]},
                                     "arguments": {"type": "string"}}}},
                  "answer": {"type": "string"}}}
    return section, schema


def _tool_calls(envelope, tools):
    """The calls an envelope holds, each with its arguments parsed; a call Codex wrote unreadably fails the run."""
    names = {t["name"] for t in tools}
    calls = []
    for c in envelope.get("tool_calls") or []:
        args = parse_json_text(c.get("arguments")) if isinstance(c, dict) else None
        if not isinstance(args, dict) or c.get("tool") not in names:
            raise BridgeError("failed", "Codex wrote a tool call Postory cannot read.")
        calls.append({"id": "call_" + uuid.uuid4().hex[:24], "name": c["tool"], "args": args})
    return calls


def generate(req, call, settings, board):
    require_subscription(board, "codex", call)
    with WorkDir(settings.work_dir) as work:
        text, images = _prompt(req.messages)
        system = with_environment(req.system, "codex")
        schema_file, wrapped, loose = None, False, False
        if req.tools:
            section, envelope = _envelope(req.tools, req.output_schema)
            system += "\n\n" + section
            schema_file = work.write("schema.json", json.dumps(envelope))
            loose = True
        elif req.output_schema is not None:
            try:
                strict, wrapped = strict_schema(req.output_schema)
                schema_file = work.write("schema.json", json.dumps(strict))
            except NotStrict:
                loose = True
                system += ("\n\n# Answer format\nAnswer with one JSON object only, no other text, valid against "
                           "this JSON Schema:\n" + json.dumps(req.output_schema))
        sysfile = work.write("system.md", system)
        files = []
        for i, img in enumerate(images, 1):
            ext = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}[img["mime_type"]]
            files.append(work.write(f"image-{i}.{ext}", img["raw"]))
        effort = req.effort or settings.codex_effort[req.tier]
        argv = _argv(settings, req.model, effort, sysfile, work, schema_file=schema_file, images=files)
        r = _run(settings, call, argv, text, work)
        if not r.completed or not r.texts:
            raise _fail(settings, board, r, call)
        board.note_allowed("codex")
        done = {"type": "done", "text": "", "tool_calls": [], "structured": None, "model": req.model,
                "usage": _usage(settings, r)}
        final = r.texts[-1]
        if req.tools:
            envelope = parse_json_text(final)
            if not isinstance(envelope, dict):
                raise BridgeError("failed", "Codex gave no answer in the requested shape.")
            done["tool_calls"] = _tool_calls(envelope, req.tools)
            final = envelope.get("answer") if isinstance(envelope.get("answer"), str) else ""
            if done["tool_calls"]:
                done["text"] = _clean(final)
                return done
            if not final.strip():
                raise BridgeError("failed", "Codex gave an empty answer.")
            r.texts = [final]
        if req.output_schema is not None:
            invalid = object()
            value = parse_json_text(final, invalid)
            if wrapped:
                value = value.get("value", invalid) if isinstance(value, dict) else invalid
            if value is invalid:
                raise BridgeError("failed", "Codex gave no answer in the requested shape.")
            call.check()
            value = drop_null_optionals(value, req.output_schema, check=call.check) if not loose else value
            call.check()
            valid = schema_validator(req.output_schema).is_valid(value)
            call.check()
            if not valid:
                raise BridgeError("failed", "Codex gave no answer in the requested shape.")
            done["structured"] = value
            done["text"] = json.dumps(value, ensure_ascii=False)
        else:
            done["text"] = _clean("\n\n".join(t for t in r.texts if t))
        if req.stream and done["text"] and req.output_schema is None:
            call.emit({"type": "text_delta", "text": done["text"]})
        return done


#: Code mode stays on for /image: in codex 0.173 the image tool, like web search, is reached through it (probe
#: 2026-12-03: with code mode off the run ended in 9 s with no picture). Its JavaScript has no file, process or
#: network access (the /search canary); /generate keeps it off.
IMAGE_CODE_MODE = True
#: A codex thread id (a UUID): the only name /image builds a path from.
THREAD_ID = re.compile(r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_BYTES = 40 * 1024 * 1024
ASPECT_WORDS = {"1:1": "1:1 (square)", "4:5": "4:5 (portrait: taller than wide)",
                "16:9": "16:9 (wide landscape: wider than tall)"}
IMAGE_SYSTEM = """You draw one picture for Postory, a social media app, with your image generation tool.

- Call the image generation tool exactly once. Pass the user's request to it as it is, word for word, with the \
output aspect ratio the user gives. Do not add to it, shorten it or reword it.
- When photos are attached, give them to the tool as the reference the request speaks of.
- Do not ask anything, do not call any other tool, and write no more than one short line after the picture."""


def _thread_dir(settings, thread):
    """The call's own folder of drawn pictures, or None: a thread id of any other shape never becomes a path,
    and a folder that is a link or lies outside generated_images is never read or removed."""
    if not isinstance(thread, str) or not THREAD_ID.match(thread):
        return None
    root = os.path.join(settings.codex_home, "generated_images")
    path = os.path.join(root, thread)
    if os.path.islink(path) or not os.path.isdir(path):
        return None
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(root):
        return None
    return path


def _drawn_png(folder):
    """The newest PNG codex wrote in the call's folder: (bytes, width, height), or None."""
    files = [os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith(".png")]
    files = [f for f in files if os.path.isfile(f) and not os.path.islink(f)]
    for path in sorted(files, key=os.path.getmtime, reverse=True):
        if os.path.getsize(path) > MAX_IMAGE_BYTES:
            continue
        with open(path, "rb") as f:
            data = f.read()
        if data[:8] == PNG_MAGIC and data[12:16] == b"IHDR":
            return data, int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return None


def _forget(settings, thread):
    """Remove only this call's own folder of drawn pictures (the bridge has read it)."""
    import shutil

    folder = _thread_dir(settings, thread)
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


def image(req, call, settings, board):
    """One picture by codex's own image tool, on the user's ChatGPT subscription: its PNG bytes. The tool is on for
    this call alone; the picture is read from $CODEX_HOME/generated_images/<thread id>/ and that folder removed."""
    require_subscription(board, "codex", call)
    with WorkDir(settings.work_dir) as work:
        sysfile = work.write("system.md", IMAGE_SYSTEM)
        files = [work.write(f"image-{i}.{IMAGE_TYPES[img['mime_type']]}", img["raw"])
                 for i, img in enumerate(req.images, 1)]
        attached = ""
        if files:
            attached = ("\n\nThe attached photo is the reference." if len(files) == 1
                        else f"\n\nThe {len(files)} attached photos, in order, are the reference.")
        prompt = f"{req.prompt}{attached}\n\nOutput aspect ratio: {ASPECT_WORDS[req.aspect]}."
        argv = _argv(settings, req.model, "low", sysfile, work, images=files, draw=True)
        r = _Run()
        try:
            _run(settings, call, argv, prompt, work, r, env={"CODEX_HOME": settings.codex_home})
            if not r.completed:
                raise _fail(settings, board, r, call)
            board.note_allowed("codex")
            folder = _thread_dir(settings, r.thread)
            found = _drawn_png(folder) if folder else None
            if found is None:  # a completed run that drew nothing: refused or not drawn, never charged
                raise BridgeError("failed", "Codex drew no picture.")
            data, width, height = found
            return Drawn(data, width, height, time.monotonic() - call.started)
        finally:
            _forget(settings, r.thread)


def search(query, call, settings, board):
    require_subscription(board, "codex", call)
    model = settings.models["codex"][settings.search_tier]
    with WorkDir(settings.work_dir) as work:
        sysfile = work.write("system.md", with_environment(SEARCH_SYSTEM, "codex"))
        schema_file = work.write("schema.json", json.dumps(SEARCH_SCHEMA))
        argv = _argv(settings, model, "low", sysfile, work, schema_file=schema_file, search=True)
        r = _run(settings, call, argv, query, work)
        if not r.completed or not r.texts:
            raise _fail(settings, board, r, call)
        if not r.searched:  # never an answer from memory passed off as a web search
            return {"content": "", "sources": []}
        found = parse_json_text(r.texts[-1]) or {}
        content = _clean(found.get("content") if isinstance(found.get("content"), str) else r.texts[-1])
        sources = [x for x in (found.get("sources") or []) if isinstance(x, dict)
                   and str(x.get("url", "")).startswith(("http://", "https://"))] or r.sources
        return {"content": content, "sources": [{"url": x["url"], "title": x.get("title") or ""} for x in sources]}
