"""Gemini through Google's official Antigravity CLI (`agy -p`), on the user's Google AI plan login.

agy has no switch for "no tools" and no system-prompt flag, so: the bridge installs one global PreToolUse hook
(``agy_gate.py``) that denies every tool unless the call's own workspace names it (a request's photos may be read,
/image may use the image tool); Postory's instructions open the user turn, which goes in on stdin (stream-json, no
argument-size limit); the caller's tools travel as Codex's strict JSON answer envelope (``--json-schema``).
Only the binary is driven: the login it keeps in its home is never read by the bridge.
Measured on agy 1.5.25, 2026-12-05 (research doc).
"""
import calendar
import json
import threading
import tempfile
import os
import shutil
import sys
import time

from .codex import _envelope, _tool_calls
from .common import (BridgeError, ClientGone, Drawn, Process, Timeout, WorkDir, clean_env, drop_null_optionals,
                     parse_json_text, schema_validator, to_png, transcript, with_environment,
                     require_subscription)
from .providers import Signin, Spec

HOME_ENV = "LOCAL_AI_GEMINI_HOME"


def _settings(e):
    return {"gemini_home": e.get(HOME_ENV) or os.environ.get(HOME_ENV)
            or os.path.join(os.path.expanduser("~"), ".agy-home")}


SPEC = Spec(
    name="gemini", display="Gemini (Antigravity)",
    # agy has no login or logout command (signing out removes the token it keeps): a launch with no login opens its menu, Google first; signed in, it stays open.
    signin=Signin((), host="accounts.google.com", pastes_code=True, answers=(("Select login method", "\r"),),
                  refused="Got an error:", keeps=(".gemini/antigravity-cli/antigravity-oauth-token",),
                  home=HOME_ENV, exits=False),
    # `agy models`, 2026-12-22 (agy 1.5.25): gemini-helium-{low,medium,high,xhigh}.
    models={"writing": "gemini-helium-medium", "chat": "gemini-helium-medium",
            "fast": "gemini-helium-low"},
    # 12-11, on Google AI Pro: `agy models` adds gemini-4-neon-{low,medium,high,xhigh} and gemini-4-carbon-{low,
    # medium,high} (see MODEL_TRIES).
    writers={"neon": "gemini-4-neon-medium", "carbon": "gemini-4-carbon-medium"},
    capabilities=frozenset({"chat", "image"}),
    # generate_image's own list, 2026-12-05; the first is the default.
    image_aspects=("1:1", "3:4", "4:3", "9:16", "16:9", "2:3", "3:2"),
    # Measured 2026-12-05: "Say pong" read 10,515 input tokens (its tool declarations stay in, denied or not).
    overhead=10500,
    reads_limits=True,  # `agy usage` reads the weekly limit
    auth_env={HOME_ENV: "/auth/gemini"},
    bin="agy",
    settings=_settings,
)

GATE_FILE = ".postory-gate.json"
GATE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agy_gate.py")
#: The image tool, and the sub-agent plumbing agy reaches it through (its image-generator sub-agent).
IMAGE_TOOLS = ("generate_image", "invoke_subagent", "manage_subagents", "send_message")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
MAX_IMAGE_BYTES = 40 * 1024 * 1024
#: Runs of a writer's model before the tier's own writes instead. 12-11, a day-old Google AI Pro login: Google's
#: model list for it changed call to call, so Neon and Carbon were refused before any turn (404, or "not a known
#: model") on about half the calls and answered on the next; the tier's own (Gemini 4 Hydrogen then) never was.
MODEL_TRIES = 3


def _env(settings, work=None):
    extra = {"HOME": settings.gemini_home}
    if work is not None:
        extra["TMPDIR"] = work.tmp
    return clean_env(extra, SPEC)


_GATE_LOCK = threading.Lock()


def install_gate(settings):
    """Write the global hook that runs agy_gate.py before every tool (only when it differs: calls run at once)."""
    hooks = {"postory-gate": {"PreToolUse": [{"matcher": "*", "hooks": [
        {"type": "command", "command": f"{sys.executable} {GATE_SCRIPT}", "timeout": 15}]}]}}
    folder = os.path.join(settings.gemini_home, ".gemini", "config")
    path = os.path.join(folder, "hooks.json")
    text = json.dumps(hooks, indent=2)
    try:
        with open(path) as f:
            if f.read() == text:
                return
    except OSError:
        pass
    os.makedirs(folder, mode=0o700, exist_ok=True)
    with _GATE_LOCK:  # calls run at once: one writer, each through its own temp file
        fd, tmp = tempfile.mkstemp(prefix="hooks.json.", suffix=".tmp", dir=folder)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)


def _gate(work, read=(), tools=()):
    with open(os.path.join(work.cwd, GATE_FILE), "w") as f:
        json.dump({"read": list(read), "tools": list(tools)}, f)


def _reset(text):
    """An ISO time agy prints ("2026-12-12T11:25:00Z") as epoch seconds, or None."""
    try:
        return calendar.timegm(time.strptime(text.strip(), "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, AttributeError):
        return None


def check(settings, call=None):
    """`agy usage` reads the login and the weekly limit without a model turn."""
    deadline = min(time.monotonic() + 20, call.deadline) if call else time.monotonic() + 20
    proc = None
    try:
        proc = Process([settings.bins["gemini"], "usage"], _env(settings), None, deadline=deadline,
                       client_gone=call.client_gone if call else None)
        lines = [line.rstrip("\n") for line in proc.lines()]
        proc.p.wait(timeout=max(0.1, deadline - time.monotonic()))
        code = proc.returncode
    except BridgeError:
        return "unavailable", None, "The agy CLI is not installed."
    except Timeout:
        return "unavailable", None, "agy usage did not answer."
    except Exception:  # noqa: BLE001 — a wait that timed out
        return "unavailable", None, "agy usage did not answer."
    finally:
        if proc:
            proc.kill()
            proc.close()
    text = "\n".join(lines) + "\n" + bytes(proc.stderr).decode("utf-8", "replace")
    if code != 0:
        # The CLI's own fixed line for a missing login (it gives no code): the allowed match.
        if "Please sign in" in text:
            return "logged_out", None, "Log in with your Google account (a Google AI plan)."
        return "unavailable", None, "agy usage failed."
    rows = [line.split("\t") for line in lines if line.count("\t") >= 3]
    if not rows:
        return "unavailable", None, "agy usage gave no answer the bridge reads."
    spent = []
    for row in rows:
        try:
            remaining = float(row[2].strip().rstrip("%"))
        except ValueError:
            continue
        if remaining <= 0:
            spent.append(_reset(row[3]) or 0)
    if spent:
        return "limited", max(spent) or None, "The Google AI plan's weekly limit is reached."
    return "ready", None, None


class _Run:
    def __init__(self):
        self.result = None
        self.conversations = set()


def _argv(settings, model, schema_file=None):
    argv = [settings.bins["gemini"], "--input-format", "stream-json", "--output-format", "stream-json",
            "--model", model, "--disable-slash-commands"]
    if schema_file:
        argv += ["--json-schema", schema_file]
    return argv + ["-p="]


def _ids(node, out):
    """Every conversation id in an event (the turn's, and a sub-agent's): their brain folders are this call's."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("conversation_id", "conversationId") and isinstance(value, str):
                out.add(value)
            else:
                _ids(value, out)
    elif isinstance(node, list):
        for value in node:
            _ids(value, out)


def _run(settings, call, argv, work, text):
    install_gate(settings)
    r = _Run()
    line = {"event": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
    proc = Process(argv, _env(settings, work), work.cwd, (json.dumps(line) + "\n").encode(), call.deadline,
                   call.client_gone)
    try:
        for e in proc.events():
            _ids(e, r.conversations)
            if e.get("event") == "result":
                r.result = e.get("result") or {}
    except Timeout:
        raise BridgeError("failed", f"Gemini did not finish within {call.timeout:g} s.")
    except ClientGone:
        raise
    finally:
        proc.close()
    return r


def _brains(settings, r):
    root = os.path.realpath(os.path.join(settings.gemini_home, ".gemini", "antigravity-cli", "brain"))
    for cid in r.conversations:
        if not cid or "/" in cid or cid.startswith("."):
            continue
        path = os.path.join(root, cid)
        if not os.path.islink(path) and os.path.isdir(path) and os.path.dirname(os.path.realpath(path)) == root:
            yield path


def _forget(settings, r):
    for path in list(_brains(settings, r)):
        shutil.rmtree(path, ignore_errors=True)


def _ok(r):
    return isinstance(r.result, dict) and r.result.get("status") == "SUCCESS"


def _refused_model(r):
    """agy refused the model before any turn: an ERROR result that spent no token (its fields, never its words)."""
    result = r.result if isinstance(r.result, dict) else {}
    usage = result.get("usage") or {}
    return result.get("status") == "ERROR" and not any(usage.get(k) for k in (
        "input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens", "total_tokens"))


def _models(req, settings):
    """The models a turn tries in order: a writer's MODEL_TRIES times, then the tier's own; the tier's once."""
    own = settings.models["gemini"][req.tier]
    return [req.model] if req.model == own else [req.model] * MODEL_TRIES + [own]


def _fail(settings, board, r, call):
    st = board.get("gemini", fresh=True, call=call)
    if st["state"] == "logged_out":
        return BridgeError("logged_out", "Gemini is not logged in.")
    if st["state"] == "limited":
        return BridgeError("limited", "The Google AI plan's weekly limit is reached.", st["resets_at"])
    if st["state"] == "unavailable":
        return BridgeError("unavailable", "The agy CLI does not answer.")
    return BridgeError("failed", ((r.result or {}).get("error") or "Gemini gave no answer.")[:300])


def _usage(settings, r):
    u = (r.result or {}).get("usage") or {}
    cached = u.get("cache_read_tokens") or 0
    return {"input_tokens": (u.get("input_tokens") or 0) + cached, "output_tokens": u.get("output_tokens") or 0,
            "cached_input_tokens": cached, "overhead_tokens": settings.overhead["gemini"]}


def _turn(system, messages, work):
    """Postory's instructions, then the conversation; each photo as a file in the workspace the model may read."""
    paths = []

    def marker(n):
        return None

    pieces = transcript(messages, image_marker=marker)
    body = []
    for kind, value in pieces:
        if kind == "text":
            body.append(value)
        else:
            ext = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}[value["mime_type"]]
            path = os.path.join(work.cwd, f"image-{len(paths) + 1}.{ext}")
            with open(path, "wb") as f:
                f.write(value["raw"])
            paths.append(path)
            body.append(f"[image {len(paths)}: the file {path} — view it with read_file]")
    text = ("# Instructions\n\n" + system.strip() + "\n\n# Conversation\n\n" + "".join(body)).strip()
    return text, paths


def api_schema(node):
    """The schema as agy may send it: Gemini's API refuses an empty string among an enum's values (a pydantic
    ``Literal["", ...]`` default, e.g. the post planner's ``length_counts``), so it is left out there; the
    answer is still checked against the schema as given, where an omitted field takes its default."""
    if isinstance(node, list):
        return [api_schema(v) for v in node]
    if not isinstance(node, dict):
        return node
    out = {k: api_schema(v) for k, v in node.items()}
    if isinstance(out.get("enum"), list) and "" in out["enum"]:
        out["enum"] = [v for v in out["enum"] if v != ""]
        if not out["enum"]:
            del out["enum"]
    return out


def generate(req, call, settings, board):
    require_subscription(board, "gemini", call)
    with WorkDir(settings.work_dir) as work:
        system = with_environment(req.system, "gemini")
        schema = None
        if req.tools:
            section, schema = _envelope(req.tools, req.output_schema)
            system += "\n\n" + section
        elif req.output_schema is not None:
            schema = req.output_schema
        text, photos = _turn(system, req.messages, work)
        _gate(work, read=photos)
        schema_file = work.write("schema.json", json.dumps(api_schema(schema))) if schema is not None else None
        for model in _models(req, settings):
            r = _Run()
            try:
                r = _run(settings, call, _argv(settings, model, schema_file), work, text)
            finally:
                _forget(settings, r)
            if not _refused_model(r):
                break
        if not _ok(r):
            raise _fail(settings, board, r, call)
        board.note_allowed("gemini")
        done = {"type": "done", "text": "", "tool_calls": [], "structured": None, "model": model,
                "usage": _usage(settings, r)}
        structured = r.result.get("structured_output")
        final = r.result.get("response") or ""
        if structured is not None and schema is not None:
            final = json.dumps(structured, ensure_ascii=False)  # the response repeats it; the field is the answer
        if req.tools:
            envelope = structured if isinstance(structured, dict) else parse_json_text(final)
            if not isinstance(envelope, dict):
                raise BridgeError("failed", "Gemini gave no answer in the requested shape.")
            done["tool_calls"] = _tool_calls(envelope, req.tools)
            final = envelope.get("answer") if isinstance(envelope.get("answer"), str) else ""
            if done["tool_calls"]:
                done["text"] = final.strip()
                return done
            if not final.strip():
                raise BridgeError("failed", "Gemini gave an empty answer.")
            structured = None
        if req.output_schema is not None:
            invalid = object()
            value = structured if structured is not None else parse_json_text(final, invalid)
            if value is invalid:
                raise BridgeError("failed", "Gemini gave no answer in the requested shape.")
            call.check()
            value = drop_null_optionals(value, req.output_schema, check=call.check)
            if not schema_validator(req.output_schema).is_valid(value):
                raise BridgeError("failed", "Gemini gave no answer in the requested shape.")
            done["structured"] = value
            done["text"] = json.dumps(value, ensure_ascii=False)
        else:
            done["text"] = final.strip()
        if req.stream and done["text"] and req.output_schema is None:
            call.emit({"type": "text_delta", "text": done["text"]})
        return done


IMAGE_SYSTEM = """You draw one picture for Postory, a social media app, with your generate_image tool.

- Draw it with generate_image exactly once (yourself or through your image-generator sub-agent). Pass the user's request as its prompt, \
word for word, and the aspect ratio the user gives. Do not add to it, shorten it or reword it.
- When reference photos are listed, view each with read_file first and draw from them as the request says.
- Do not ask anything, call no other tool, and write no more than one short line after the picture."""


def _drawn(settings, r, started):
    """The newest picture file the turn wrote into its own brain folders after it started."""
    found = []
    for brain in _brains(settings, r):
        for folder, dirs, files in os.walk(brain):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(folder, d))]
            for name in files:
                path = os.path.join(folder, name)
                if name.lower().endswith(IMAGE_EXT) and not os.path.islink(path) and os.path.isfile(path) \
                        and os.path.getmtime(path) >= started and os.path.getsize(path) <= MAX_IMAGE_BYTES:
                    found.append(path)
    return max(found, key=os.path.getmtime) if found else None


def image(req, call, settings, board):
    """One picture by Antigravity's image tool (Nano Banana) on the user's Google AI plan, as PNG bytes."""
    require_subscription(board, "gemini", call)
    started = time.time() - 1
    with WorkDir(settings.work_dir) as work:
        r = _Run()
        try:
            refs = []
            for i, img in enumerate(req.images, 1):
                ext = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}[img["mime_type"]]
                refs.append(work.write(f"cwd/reference-{i}.{ext}", img["raw"]))
            _gate(work, read=refs, tools=IMAGE_TOOLS)
            listed = ("\n\nReference photos:\n" + "\n".join(f"- {p}" for p in refs)) if refs else ""
            text = (f"# Instructions\n\n{IMAGE_SYSTEM}\n\n# Request\n\n{req.prompt}\n\n"
                    f"Aspect ratio: {req.aspect}{listed}")
            r = _run(settings, call, _argv(settings, req.model), work, text)
            path = _drawn(settings, r, started)
            if path is None:
                if not _ok(r):
                    raise _fail(settings, board, r, call)
                raise BridgeError("failed", "Gemini drew no picture.")
            board.note_allowed("gemini")
            with open(path, "rb") as f:
                png, width, height = to_png(f.read())
            return Drawn(png, width, height, time.monotonic() - call.started)
        finally:
            _forget(settings, r)
