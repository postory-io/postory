"""Grok Build (`grok -p`) as a model, a painter and a video maker, on the user's SuperGrok / X Premium+ login.

Chat: every built-in tool but one harmless one is off (``--tools`` with a single name: an empty list means all of
them), the caller's tools travel as Codex's strict JSON answer envelope, and any tool the stream shows starting
other than the allowed ones kills the run before it acts. Pictures and clips: only grok's own Imagine tools are on
(``image_gen``, ``image_edit``; ``image_to_video``, ``reference_to_video``), the file is read from the path the
tool's result names, inside this call's own session folder of ``$GROK_HOME/sessions``, and that folder is removed.
Measured on grok 1.0.104, 2026-12-05 (research doc).
"""
import json
import logging
import os
import shutil
import threading
import tempfile
import sys
import time
import urllib.parse

from .codex import _envelope, _tool_calls
from .common import (BridgeError, ClientGone, Drawn, Process, Timeout, WorkDir, clean_env, drop_null_optionals,
                     fit_inline_images, parse_json_text, schema_validator, to_png, transcript, with_environment,
                     require_subscription)
from .providers import Signin, Spec

log = logging.getLogger("ai-bridge")


def _settings(e):
    return {"grok_home": e.get("GROK_HOME") or os.environ.get("GROK_HOME")
            or os.path.join(os.path.expanduser("~"), ".grok")}


SPEC = Spec(
    name="grok", display="Grok",
    # `grok login` keeps the old login until the new one is in (12-05: cancelled, still logged in).
    signin=Signin(("login", "--device-auth"), host="accounts.x.ai", shows_code=True, logout=("logout",)),
    # `grok models` on a SuperGrok-class login, 2026-12-05: grok-4.7 (default), grok-4.7-build-fast, 4.6, 4.5.
    models={"writing": "grok-4.7", "chat": "grok-4.7", "fast": "grok-4.7-build-fast"},
    capabilities=frozenset({"chat", "image", "video"}),
    # image_gen's own list (no 4:5); the first is the default.
    image_aspects=("1:1", "16:9", "9:16", "3:2", "2:3"),
    video_aspects=("16:9", "9:16", "1:1"),
    video_max_s=10,  # image_to_video makes 6 or 10 s
    # Measured 2026-12-05: a one-line prompt with a one-line system prompt read 5,762 input tokens.
    overhead=5750,
    auth_env={"GROK_HOME": "/auth/grok"},
    settings=_settings,
)

#: The one built-in tool a chat run keeps (``--tools`` cannot name none): a to-do list in the CLI's memory.
CHAT_TOOLS = ("todo_write",)
IMAGE_TOOLS = ("image_gen", "image_edit")
VIDEO_TOOLS = ("image_gen", "image_to_video", "reference_to_video")
#: Always on in grok, whatever ``--tools`` says: it only looks tools up by name (before image_gen).
LOOKUP = ("search_tool",)
SPENT = "Your Grok plan's usage is used up for now."
COMMON_FLAGS = ("--no-memory", "--no-subagents", "--no-plan", "--disable-web-search", "--verbatim",
                "--output-format", "stream-json")
MAX_MEDIA_BYTES = 512 * 1024 * 1024


def check(settings, call=None):
    """`grok models` reads the login without a model turn; only a grok.com (subscription) login is ready."""
    deadline = min(time.monotonic() + 20, call.deadline) if call else time.monotonic() + 20
    try:
        first = _models(settings, call, deadline)
        # The 6 h access token, once spent, reads so on the very run that renews it: ask once more.
        if first.startswith("You are not authenticated"):
            first = _models(settings, call, deadline)
    except BridgeError:
        return "unavailable", None, "The grok CLI is not installed."
    except Timeout:
        return "unavailable", None, "grok models did not answer."
    # The CLI's own fixed lines for these cases (it gives no code): the allowed match.
    if first.startswith("You are logged in with grok.com"):
        return "ready", None, None
    if first.startswith("You are not authenticated") or first.startswith("You are logged in"):
        return "logged_out", None, "Log in with your SuperGrok or X Premium+ account."
    return "unavailable", None, "grok models gave no answer the bridge reads."


def _models(settings, call, deadline):
    """The first line of `grok models`, the run left to end: it renews the token only then (12-05: a check that
    killed it at that line left Grok "not logged in" for good, 6 h after each sign-in)."""
    proc = None
    try:
        proc = Process([settings.bins["grok"], "models"], clean_env(spec=SPEC), None, deadline=deadline,
                       client_gone=call.client_gone if call else None)
        lines = [line.strip() for line in proc.lines()]
        return next((line for line in lines if line), "")
    finally:
        if proc:
            proc.close()


def _session_root(settings, work):
    """This call's own session folder in $GROK_HOME/sessions (named by the cwd, which is the call's alone)."""
    return os.path.join(settings.grok_home, "sessions", urllib.parse.quote(work.cwd, safe=""))


def _forget(settings, work):
    root = os.path.realpath(os.path.join(settings.grok_home, "sessions"))
    path = _session_root(settings, work)
    if os.path.islink(path) or not os.path.isdir(path) or os.path.dirname(os.path.realpath(path)) != root:
        return
    shutil.rmtree(path, ignore_errors=True)


#: The arguments of grok's media tools that name a picture it reads (1.0.104: image_edit/image_to_video ``image``,
#: reference_to_video ``images``, ``first_frame``, ``last_frame``, ``keyframes[].image``).
_INPUT_KEYS = ("image", "images", "first_frame", "last_frame", "keyframes")


def _inputs_ok(settings, work, arguments):
    """Every picture a tool call reads is this call's own: a file the bridge wrote for it (``work.path``) or one the
    call made in its own session folder. A URL or any other path is refused (the container holds every login)."""
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else (arguments or {})
    except ValueError:
        return False
    if not isinstance(args, dict):
        return False
    paths = []
    for key in _INPUT_KEYS:
        value = args.get(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = item.get("image")
            if item is not None:
                paths.append(item)
    roots = [os.path.realpath(work.path), os.path.realpath(_session_root(settings, work))]
    for path in paths:
        if not isinstance(path, str) or not os.path.isabs(path):
            return False
        real = os.path.realpath(path)
        if not any(real.startswith(root + os.sep) for root in roots):
            return False
    return True


def _made(settings, work, path):
    """The file a tool result named, only when it is a regular file inside this call's session folder."""
    if not isinstance(path, str) or not path:
        return None
    root = os.path.realpath(_session_root(settings, work))
    real = os.path.realpath(path)
    if not real.startswith(root + os.sep) or os.path.islink(path) or not os.path.isfile(real):
        return None
    if os.path.getsize(real) > MAX_MEDIA_BYTES:
        return None
    return real


class _Run:
    def __init__(self):
        self.texts = []
        self.result = None
        self.made = []          # (tool name, path) of each media tool that succeeded, in order
        self.failed = None
        self.stray = False      # Grok reached for a tool it was not given (killed before it ran)
        self.http_status = None  # the HTTP status Grok's own error names on stderr (402: the plan's use is spent)
        self.init = None


def _argv(settings, model, sysfile, work, tools, *, prompt_file=None, prompt_json=None, schema=None, effort=None):
    argv = [settings.bins["grok"]]
    argv += ["--prompt-file", prompt_file] if prompt_file else ["--prompt-json", prompt_json]
    argv += list(COMMON_FLAGS) + ["--tools", ",".join(tools), "--system-prompt-file", sysfile, "-m", model,
                                  "--cwd", work.cwd]
    if tools != CHAT_TOOLS:
        argv += ["--always-approve"]  # the media tools alone are on: approving them is the point
    if schema is not None:
        argv += ["--json-schema", json.dumps(schema)]
    if effort:
        argv += ["--reasoning-effort", effort]
    return argv


GATE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "grok_gate.py")
_GATE_LOCK = threading.Lock()


def install_gate(settings):
    """Write grok's PreToolUse hook ($GROK_HOME/hooks, loaded by every headless run; ``failClosed``: a gate that
    cannot run denies the call) — only when it differs: calls run at once. It decides each tool call before it runs
    (``grok_gate.py``); the stream guard in :func:`_run` sees a call only once it started."""
    hooks = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
        {"type": "command", "command": f"{sys.executable} {GATE_SCRIPT}", "timeout": 15, "failClosed": True}]}]}}
    folder = os.path.join(settings.grok_home, "hooks")
    path = os.path.join(folder, "postory-gate.json")
    text = json.dumps(hooks, indent=2)
    try:
        with open(path) as f:
            if f.read() == text:
                return
    except OSError:
        pass
    os.makedirs(folder, mode=0o700, exist_ok=True)
    with _GATE_LOCK:
        fd, tmp = tempfile.mkstemp(prefix="postory-gate.", suffix=".tmp", dir=folder)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)


def _run(settings, call, argv, work, allowed):
    install_gate(settings)
    r = _Run()
    proc = Process(argv, clean_env({"TMPDIR": work.tmp}, SPEC), work.cwd, None, call.deadline, call.client_gone)
    try:
        for e in proc.events():
            kind = e.get("type")
            if kind == "system" and e.get("subtype") == "init":
                r.init = e
            elif kind == "assistant":
                for block in (e.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                        r.texts.append(block["text"])
            elif kind == "tool_call":
                tc = e.get("tool_call") or {}
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else None
                name = fn.get("name") if fn else None
                if name not in allowed and name not in LOOKUP:  # a shell, a file or any other tool: stopped
                    proc.kill()
                    r.stray = True
                    log.info("grok reached for a tool it was not given: %s", str(name)[:40])
                    r.failed = f"Grok tried to use a tool Postory does not allow ({str(name)[:40]})."
                    break
                if e.get("subtype") == "started" and not _inputs_ok(settings, work, fn.get("arguments")):
                    proc.kill()  # a picture outside this call's own files (another session's, a login): stopped
                    log.info("grok gave %s a file outside this call", str(name)[:40])
                    r.failed = "Grok tried to read a file that is not part of this request."
                    break
                if e.get("subtype") == "completed":  # the result sits beside the call's arguments
                    result = fn.get("result") if isinstance(fn.get("result"), dict) else {}
                    ok = result.get("success") if isinstance(result.get("success"), dict) else {}
                    if ok.get("path"):
                        r.made.append((name, ok["path"]))
            elif kind == "result":
                r.result = e
    except Timeout:
        proc.close()  # a spent plan can hang the run until the deadline: its 402 still names the limit
        if _http_status(bytes(proc.stderr)) in (402, 429):
            raise BridgeError("limited", SPENT)
        raise BridgeError("failed", f"Grok did not finish within {call.timeout:g} s.")
    except ClientGone:
        raise
    finally:
        proc.close()
    r.http_status = _http_status(bytes(proc.stderr))
    if r.init is not None and r.init.get("apiKeySource") not in (None, "login"):
        raise BridgeError("logged_out", "Grok runs on an API key here, not your subscription: log in with grok.com.")
    return r


def _http_status(err):
    """The ``http_status`` of the JSON error grok prints on stderr when a model call is refused (1.0.104:
    ``Error: Internal error: {"message": ..., "http_status": 402}``); None when it printed none."""
    text = err.decode("utf-8", "replace")
    start = text.find("{")
    if start < 0:
        return None
    try:
        status = json.JSONDecoder().raw_decode(text[start:])[0].get("http_status")
    except (ValueError, AttributeError):
        return None
    return status if isinstance(status, int) else None


def _run_once_more(settings, call, argv, work, allowed, board=None):
    """``_run``, once more when Grok reached for a tool it was not given before it made anything: a stray reach is
    killed before it acts and the next run usually goes straight (live 12-05: a no-tool router call, and a clip from
    an opening frame that first reached for another tool, each failed a video)."""
    try:
        r = _run(settings, call, argv, work, allowed)
        if r.stray and not r.made:
            call.check()
            r = _run(settings, call, argv, work, allowed)
    except BridgeError as exc:  # a limit read after a deadline: noted on the board like every other
        if exc.code == "limited" and board is not None:
            board.note_limited("grok")
        raise
    return r


def _fail(settings, board, r, call):
    st = board.get("grok", fresh=True, call=call)
    if st["state"] == "logged_out":
        return BridgeError("logged_out", "Grok is not logged in.")
    if st["state"] == "unavailable":
        return BridgeError("unavailable", "The Grok CLI does not answer.")
    if r.http_status in (402, 429):  # live 12-05: 402 "Grok Build usage balance exhausted" when the plan's use is spent
        board.note_limited("grok")  # menus, Settings and /status read it as limited, not ready (grok gives no reset)
        return BridgeError("limited", SPENT)
    message = r.failed or ((r.result or {}).get("result") if (r.result or {}).get("is_error") else None)
    return BridgeError("failed", (message or "Grok gave no answer.")[:300])


def _usage(settings, r):
    u = (r.result or {}).get("usage") or {}
    cached = u.get("cacheReadTokens") or 0
    return {"input_tokens": (u.get("inputTokens") or 0) + cached + (u.get("cacheWriteTokens") or 0),
            "output_tokens": u.get("outputTokens") or 0, "cached_input_tokens": cached,
            "overhead_tokens": settings.overhead["grok"]}


def _ok(r):
    return r.failed is None and isinstance(r.result, dict) and r.result.get("subtype") == "success" \
        and not r.result.get("is_error")


def _inline_budget(text, pictures):
    """The base64 bytes the pictures may take in grok's one ``--prompt-json`` argument (Linux caps one at 128 KiB):
    110 KB less the text as it is serialized (UTF-8, unescaped) and each block's own JSON. Negative when the text
    alone fills it: ``fit_inline_images`` then refuses with a typed bad_request, never an E2BIG at spawn."""
    return 110_000 - len(json.dumps(text, ensure_ascii=False).encode()) - 64 * (pictures + 1)


def _prompt_args(work, messages):
    """The prompt as a file (text alone), or as ACP content blocks inline when it carries pictures: grok takes
    pictures only inline, in one argument, so they are shrunk to fit it (``fit_inline_images``)."""
    pieces = transcript(messages, image_marker=lambda n: f"[image {n}, attached]")
    text = "".join(v for k, v in pieces if k == "text")
    images = [v for k, v in pieces if k == "image"]
    if not images:
        return {"prompt_file": work.write("prompt.txt", text)}
    blocks = [{"type": "text", "text": text}]
    blocks += [{"type": "image", "mimeType": mime, "data": data} for mime, data in fit_inline_images(
        [img["raw"] for img in images], budget=_inline_budget(text, len(images)))]
    return {"prompt_json": json.dumps(blocks, ensure_ascii=False)}


def generate(req, call, settings, board):
    require_subscription(board, "grok", call)
    with WorkDir(settings.work_dir) as work:
        try:
            system = with_environment(req.system, "grok")
            schema = None
            if req.tools:
                section, schema = _envelope(req.tools, req.output_schema)
                system += "\n\n" + section
            elif req.output_schema is not None:
                schema = req.output_schema
            sysfile = work.write("system.md", system)
            argv = _argv(settings, req.model, sysfile, work, CHAT_TOOLS, schema=schema, effort=req.effort,
                         **_prompt_args(work, req.messages))
            r = _run_once_more(settings, call, argv, work, CHAT_TOOLS, board)
        finally:
            _forget(settings, work)
        if not _ok(r):
            raise _fail(settings, board, r, call)
        board.note_allowed("grok")
        done = {"type": "done", "text": "", "tool_calls": [], "structured": None, "model": req.model,
                "usage": _usage(settings, r)}
        structured = r.result.get("structured_output")
        final = r.texts[-1] if r.texts else (r.result.get("result") or "")
        if req.tools:
            envelope = structured if isinstance(structured, dict) else parse_json_text(final)
            if not isinstance(envelope, dict):
                raise BridgeError("failed", "Grok gave no answer in the requested shape.")
            done["tool_calls"] = _tool_calls(envelope, req.tools)
            final = envelope.get("answer") if isinstance(envelope.get("answer"), str) else ""
            if done["tool_calls"]:
                done["text"] = final.strip()
                return done
            if not final.strip():
                raise BridgeError("failed", "Grok gave an empty answer.")
            structured = None
        if req.output_schema is not None:
            invalid = object()
            value = structured if structured is not None and not req.tools else parse_json_text(final, invalid)
            if value is invalid:
                raise BridgeError("failed", "Grok gave no answer in the requested shape.")
            call.check()
            value = drop_null_optionals(value, req.output_schema, check=call.check)
            if not schema_validator(req.output_schema).is_valid(value):
                raise BridgeError("failed", "Grok gave no answer in the requested shape.")
            done["structured"] = value
            done["text"] = json.dumps(value, ensure_ascii=False)
        else:
            done["text"] = final.strip()
        if req.stream and done["text"] and req.output_schema is None:
            call.emit({"type": "text_delta", "text": done["text"]})
        return done


IMAGE_SYSTEM = """You draw one picture for Postory, a social media app, with your image tools.

- Call exactly one tool, exactly once: `image_edit` when reference photos are listed below (pass every listed path \
in `image`, in order), otherwise `image_gen`.
- Copy the user's request into `prompt` exactly as written, character for character: never add detail, style, \
lighting or anything else, never shorten or reword it. The picture model reads it as the user wrote it.
- Pass the aspect ratio the user gives as `aspect_ratio`.
- The reference photos are also shown to you here: never open their files.
- Do not ask anything, call no other tool, and write no more than one short line after the picture."""

VIDEO_SYSTEM = """You make one short video for Postory, a social media app, with your video tools.

- When reference photos are listed below: call `reference_to_video` exactly once, with the user's request as the \
`prompt`, every listed path in `images` (in order), and the given `aspect_ratio`, `duration` and \
`resolution_name`.
- When an opening frame is given below: call `image_to_video` exactly once with that path as `image`, the user's \
request as the `prompt`, and the given `duration` and `resolution_name`; draw no picture of your own.
- Any opening frame or reference photo is also shown to you here: never open its file.
- Otherwise: first call `image_gen` exactly once for the video's opening frame, with the user's request as the \
`prompt` and the given `aspect_ratio`; then call `image_to_video` exactly once with that picture's path as \
`image`, the user's request as the `prompt`, and the given `duration` and `resolution_name`.
- Copy the user's request into every `prompt` exactly as written, character for character: never add detail, \
style or anything else, never shorten or reword it. Do not ask anything, call no other tool, and write no more than one \
short line after the video."""


def _media_prompt(work, text, images):
    """A picture's or clip's prompt; with photos, each also shown inline (shrunk) beside the paths its tool takes, so
    Grok sees them without a file tool (live 12-05: a clip from a frame first reached for one and failed)."""
    try:
        shown = fit_inline_images([img["raw"] for img in images], budget=_inline_budget(text, len(images)))
    except BridgeError:  # a picture this side cannot shrink still goes by its path, as before
        shown = []
    if not shown:
        return {"prompt_file": work.write("prompt.txt", text)}
    blocks = [{"type": "text", "text": text}]
    blocks += [{"type": "image", "mimeType": mime, "data": data} for mime, data in shown]
    return {"prompt_json": json.dumps(blocks, ensure_ascii=False)}


def _write_image(work, name, img):
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}[img["mime_type"]]
    return work.write(f"{name}.{ext}", img["raw"])


def _frame(work, img):
    return f"\n\nOpening frame: {_write_image(work, 'opening-frame', img)}"


def _references(work, images):
    paths = []
    for i, img in enumerate(images, 1):
        paths.append(_write_image(work, f"reference-{i}", img))
    if not paths:
        return ""
    return "\n\nReference photos:\n" + "\n".join(f"- {p}" for p in paths)


def image(req, call, settings, board):
    """One picture by Grok Imagine on the user's subscription, as PNG bytes."""
    require_subscription(board, "grok", call)
    with WorkDir(settings.work_dir) as work:
        try:
            sysfile = work.write("system.md", IMAGE_SYSTEM)
            prompt = f"{req.prompt}\n\nAspect ratio: {req.aspect}{_references(work, req.images)}"
            argv = _argv(settings, req.model, sysfile, work, IMAGE_TOOLS, **_media_prompt(work, prompt, req.images))
            r = _run_once_more(settings, call, argv, work, IMAGE_TOOLS, board)
            if not _ok(r) and not r.made:
                raise _fail(settings, board, r, call)
            board.note_allowed("grok")
            path = next((_made(settings, work, p) for _, p in reversed(r.made) if _made(settings, work, p)), None)
            if path is None:  # a run that drew nothing: refused or not drawn
                raise BridgeError("failed", "Grok drew no picture.")
            with open(path, "rb") as f:
                png, width, height = to_png(f.read())
            return Drawn(png, width, height, time.monotonic() - call.started)
        finally:
            _forget(settings, work)


def video(req, call, settings, board):
    """One clip by Grok Imagine on the user's subscription: its path inside the job's own folder."""
    require_subscription(board, "grok", call)
    with WorkDir(settings.work_dir) as work:
        try:
            sysfile = work.write("system.md", VIDEO_SYSTEM)
            images = _frame(work, req.images[0]) if req.start_frame else _references(work, req.images)
            prompt = (f"{req.prompt}\n\nAspect ratio: {req.aspect}\nDuration: {req.duration_s} seconds\n"
                      f"Resolution: 720p{images}")
            argv = _argv(settings, req.model, sysfile, work, VIDEO_TOOLS, **_media_prompt(work, prompt, req.images))
            r = _run_once_more(settings, call, argv, work, VIDEO_TOOLS, board)
            clips = [p for name, p in r.made if name in ("image_to_video", "reference_to_video")]
            path = next((_made(settings, work, p) for p in reversed(clips) if _made(settings, work, p)), None)
            if path is None:
                if not _ok(r):
                    raise _fail(settings, board, r, call)
                raise BridgeError("failed", "Grok made no video.")
            board.note_allowed("grok")
            target = os.path.join(req.out_dir, "video.mp4")
            shutil.copyfile(path, target)
            return target
        finally:
            _forget(settings, work)
