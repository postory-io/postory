"""What every provider shares: settings, the request shapes, the CLI process runner, the transcript, schemas.

Which providers exist, and what each runs, can do and needs, is the registry's (``providers.py``, each provider
module's ``SPEC``); the tables below are derived from it.
"""
import copy
import importlib
import importlib.util
import math
import base64
import binascii
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from jsonschema.validators import validator_for

TIERS = ("writing", "chat", "fast")
EFFORTS = ("low", "medium", "high")
ERROR_CODES = ("logged_out", "limited", "unavailable", "bad_request", "failed")
#: Derived from the registry when first read (``__getattr__`` below): the provider names, in order; tier ->
#: model; the models a request may name (its ``writer``: the ``writing`` and ``chat`` tiers' model then, the fast
#: tier stays the provider's); the login command of each.
DERIVED = ("PROVIDERS", "DEFAULT_MODELS", "WRITERS")
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
STUB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_stub.py")

# The only variables a CLI process inherits, with its own provider's login-home variables (its SPEC's auth_env).
# Never an API key: a subscription login is the point.
ENV_PASS = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ",
            "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "SYSTEMROOT", "USERPROFILE", "APPDATA",
            "LOCALAPPDATA")


# ---------------------------------------------------------------- the registry

_registry = None


def _package_alone():
    """This folder imported as a package under a private name: for this file loaded alone by its path (Postory's
    back/ tests read the bridge's names and limits that way), where a relative import has no package."""
    name = "_local_ai_bridge"
    if name not in sys.modules:
        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location(name, os.path.join(here, "__init__.py"),
                                                      submodule_search_locations=[here])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return name


def registry():
    """``{name: provider module}``, in the registry's order. Loaded when first asked, never at import: the provider
    modules import this one."""
    global _registry
    if _registry is None:
        package = __package__ or _package_alone()
        _registry = importlib.import_module(package + ".providers").load(package)
    return _registry


def tables(providers=None):
    specs = [m.SPEC for m in (registry() if providers is None else providers).values()]
    return {"PROVIDERS": tuple(s.name for s in specs),
            "DEFAULT_MODELS": {s.name: dict(s.models) for s in specs},
            "WRITERS": {s.name: dict(s.writers) for s in specs}}


def __getattr__(name):  # PEP 562: PROVIDERS, DEFAULT_MODELS, WRITERS, read from the registry
    if name in DERIVED:
        return tables()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def env_int(e, name, default):
    try:
        return int(e.get(name, default))
    except ValueError:
        return default


class Settings:
    def __init__(self, environ=None, providers=None):
        e = os.environ if environ is None else environ
        #: name -> provider module (its SPEC and functions): the registry's, unless a test names its own.
        self.providers = dict(registry() if providers is None else providers)
        specs = {p: m.SPEC for p, m in self.providers.items()}
        self.host = e.get("LOCAL_AI_HOST", "127.0.0.1")
        #: What a caller's header must hold: the app's LOCAL_AI_BRIDGE_SECRET.
        self.secret = e.get("LOCAL_AI_BRIDGE_SECRET") or self.PLAIN_SECRET
        self.plain_secret_ok = e.get("LOCAL_AI_PLAIN_SECRET_OK") == "1"
        self.port = int(e.get("LOCAL_AI_PORT", "8765"))
        self.bins = {p: e.get(f"LOCAL_AI_{p.upper()}_BIN", s.command) for p, s in specs.items()}
        self.models = {p: {t: e.get(f"LOCAL_AI_MODEL_{p.upper()}_{t.upper()}", m) for t, m in s.models.items()}
                       for p, s in specs.items()}
        self.writers = {p: {w: e.get(f"LOCAL_AI_WRITER_{p.upper()}_{w.upper()}", m) for w, m in s.writers.items()}
                        for p, s in specs.items()}
        self.concurrency = max(1, int(e.get("LOCAL_AI_MAX_CONCURRENCY", "3")))
        self.max_timeout = max(5, int(e.get("LOCAL_AI_MAX_TIMEOUT", "600")))
        self.status_ttl = float(e.get("LOCAL_AI_STATUS_TTL", "10"))
        self.search_tier = e.get("LOCAL_AI_SEARCH_TIER", "chat")
        self.max_body = int(e.get("LOCAL_AI_MAX_BODY_MB", "64")) * 1024 * 1024
        self.work_dir = e.get("LOCAL_AI_WORK_DIR") or None
        # The tier that drives a provider's image or video tool (the fast one: it only passes the request on).
        self.image_tier = e.get("LOCAL_AI_IMAGE_TIER", "fast")
        self.video_tier = e.get("LOCAL_AI_VIDEO_TIER", "fast")
        # A video job's longest run, and how long a finished job's result is kept until acknowledged.
        self.max_video_timeout = max(5, int(e.get("LOCAL_AI_MAX_VIDEO_TIMEOUT", "1800")))
        self.video_keep = float(e.get("LOCAL_AI_VIDEO_KEEP", "3600"))
        # What each CLI adds to the prompt (its own scaffolding): its SPEC's measure.
        self.overhead = {p: env_int(e, f"LOCAL_AI_OVERHEAD_{p.upper()}", s.overhead) for p, s in specs.items()}
        for p, s in specs.items():  # a provider's own settings (its login home, its efforts)
            for key, value in (s.settings(e) if s.settings else {}).items():
                if hasattr(self, key):
                    raise RuntimeError(f"{p}: its setting {key} is already a bridge setting.")
                setattr(self, key, value)

    #: The secret a caller sends when none is set: anyone who can reach the bridge knows it.
    PLAIN_SECRET = "1"

    def refusal(self):
        """Why the bridge must not start, or None. With the plain secret only this computer may reach it: on any
        other address whoever reaches the port spends the owner's subscriptions. The dev stack's own network,
        which publishes no port, says so by LOCAL_AI_PLAIN_SECRET_OK=1 (local_ai/compose.yml)."""
        loopback = self.host in ("localhost", "::1") or self.host.startswith("127.")
        if self.secret != self.PLAIN_SECRET or loopback or self.plain_secret_ok:
            return None
        return (f"LOCAL_AI_BRIDGE_SECRET is not set and the bridge listens on {self.host}: set the same random "
                "secret here and in the app (./setup.sh writes one), or listen on 127.0.0.1.")

    def spec(self, provider):
        return self.providers[provider].SPEC

    def able(self, capability):
        """The providers that can do it (chat, search, image, video), in the registry's order."""
        return tuple(p for p, m in self.providers.items() if capability in m.SPEC.capabilities)


def ensure_config_dirs(environ=None, providers=None):
    """Create HOME and every provider's declared login home (its SPEC's auth_env) when set and missing: a fresh
    volume is empty, and a CLI may refuse a login home that does not exist (it then reads as unavailable instead
    of logged out)."""
    e = os.environ if environ is None else environ
    keys = ["HOME"]
    for module in (registry() if providers is None else providers).values():
        keys += [k for k in module.SPEC.auth_env if k not in keys]
    for key in keys:
        path = e.get(key)
        if path and not os.path.isdir(path):
            os.makedirs(path, mode=0o700, exist_ok=True)


class BridgeError(Exception):
    """A failure the caller sees as one `error` line: code is one of ERROR_CODES."""

    def __init__(self, code, message, resets_at=None):
        super().__init__(message)
        self.code = code if code in ERROR_CODES else "failed"
        self.message = message
        self.resets_at = resets_at

    def as_dict(self):
        return {"code": self.code, "message": self.message, "resets_at": self.resets_at}


def iso(epoch):
    if not epoch:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(epoch)))
    except (TypeError, ValueError, OverflowError):
        return None


def clean_env(extra=None, spec=None):
    """ENV_PASS, plus the login-home variables of the provider whose CLI runs (``spec``: its SPEC), plus extra."""
    keys = ENV_PASS + tuple(spec.auth_env if spec is not None else ())
    env = {k: os.environ[k] for k in keys if os.environ.get(k)}
    env.update(extra or {})
    return env


# ---------------------------------------------------------------- request


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _str(body, key, what):
    value = body.get(key)
    if value is not None and not isinstance(value, str):
        raise BridgeError("bad_request", f"{what} must be a string.")
    return value


class Request:
    """A validated /generate request (contract: local_ai/README.md). Any wrong shape is a bad_request."""

    def __init__(self, body, settings):
        try:
            self._read(body, settings)
        except BridgeError:
            raise
        except (TypeError, AttributeError, ValueError, KeyError):  # a shape no check below foresaw
            raise BridgeError("bad_request", "The request does not have the documented shape.")

    def _read(self, body, settings):
        if not isinstance(body, dict):
            raise BridgeError("bad_request", "The body must be a JSON object.")
        self.provider = _str(body, "provider", "provider")
        if self.provider not in settings.able("chat"):
            raise BridgeError("bad_request", "provider must be one of " + ", ".join(settings.able("chat")) + ".")
        self.tier = _str(body, "tier", "tier") or "chat"
        if self.tier not in TIERS:
            raise BridgeError("bad_request", "tier must be writing, chat or fast.")
        self.model = settings.models[self.provider][self.tier]
        self.writer = _str(body, "writer", "writer")
        if self.writer is not None:
            if self.writer not in settings.writers[self.provider]:
                raise BridgeError("bad_request", "writer must be "
                                  + " or ".join([*settings.writers[self.provider], "null"]) + ".")
            if self.tier != "fast":  # the picked model runs the chat and its writing
                self.model = settings.writers[self.provider][self.writer]
        self.system = _str(body, "system", "system") or ""
        self.effort = _str(body, "effort", "effort")
        if self.effort not in (None,) + EFFORTS:
            raise BridgeError("bad_request", "effort must be low, medium, high or null.")
        stream = body.get("stream")
        if stream is not None and not isinstance(stream, bool):
            raise BridgeError("bad_request", "stream must be true, false or null.")
        self.stream = bool(stream)
        timeout = body.get("timeout")
        if timeout is None:
            timeout = 120
        if not _number(timeout) or not math.isfinite(timeout) or timeout <= 0:
            raise BridgeError("bad_request", "timeout must be a positive number of seconds.")
        self.timeout = min(float(timeout), settings.max_timeout)
        self.output_schema = body.get("output_schema")
        if self.output_schema is not None and not isinstance(self.output_schema, dict):
            raise BridgeError("bad_request", "output_schema must be a JSON Schema object or null.")
        tools = body.get("tools")
        if tools is not None and not isinstance(tools, list):
            raise BridgeError("bad_request", "tools must be a list or null.")
        self.tools = [self._tool(t) for t in tools or []]
        if len({t["name"] for t in self.tools}) != len(self.tools):
            raise BridgeError("bad_request", "tool names must be unique.")
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise BridgeError("bad_request", "messages must be a non-empty list.")
        self.messages = [self._message(m) for m in messages]

    @staticmethod
    def _tool(t):
        if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not TOOL_NAME.fullmatch(t["name"]):
            raise BridgeError("bad_request", "each tool needs a name of 1-64 letters, digits, _ or -.")
        description = _str(t, "description", f"tool {t['name']}: description") or ""
        schema = t.get("input_schema")
        if schema is None:
            schema = {"type": "object", "properties": {}}
        if not isinstance(schema, dict):
            raise BridgeError("bad_request", f"tool {t['name']}: input_schema must be an object.")
        schema = dict(schema)
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        if schema["type"] != "object" or not isinstance(schema["properties"], dict):
            raise BridgeError("bad_request", f"tool {t['name']}: input_schema must describe an object.")
        return {"name": t["name"], "description": description, "input_schema": schema}

    @staticmethod
    def _message(m):
        if not isinstance(m, dict) or m.get("role") not in ("user", "model"):
            raise BridgeError("bad_request", "each message needs role user or model.")
        parts = m.get("parts")
        if not isinstance(parts, list):
            raise BridgeError("bad_request", "each message needs a parts list.")
        out = []
        for p in parts:
            kind = p.get("type") if isinstance(p, dict) else None
            if kind == "text":
                if not isinstance(p.get("text"), str):
                    raise BridgeError("bad_request", "a text part needs text.")
                if p["text"]:
                    out.append({"type": "text", "text": p["text"]})
            elif kind == "image":
                mime, data = p.get("mime_type"), p.get("data")
                if not isinstance(mime, str) or mime not in IMAGE_TYPES:
                    raise BridgeError("bad_request", "an image must be PNG, JPEG, GIF or WebP.")
                if not isinstance(data, str):
                    raise BridgeError("bad_request", "image data must be base64.")
                try:
                    raw = base64.b64decode(data, validate=True)
                except (binascii.Error, ValueError):
                    raise BridgeError("bad_request", "image data must be base64.")
                if not raw or len(raw) > MAX_IMAGE_BYTES:
                    raise BridgeError("bad_request", "an image must hold 1 byte to 20 MB.")
                out.append({"type": "image", "mime_type": mime, "data": data, "raw": raw})
            elif kind in ("tool_call", "tool_result"):
                if not isinstance(p.get("name"), str) or not p["name"]:
                    raise BridgeError("bad_request", f"a {kind} part needs a name.")
                call_id = p.get("id")
                if call_id is not None and not isinstance(call_id, (str, int)) or isinstance(call_id, bool):
                    raise BridgeError("bad_request", f"a {kind} part's id must be a string.")
                part = {"type": kind, "id": "" if call_id is None else str(call_id), "name": p["name"]}
                if kind == "tool_call":
                    args = p.get("args")
                    if args is not None and not isinstance(args, dict):
                        raise BridgeError("bad_request", "a tool_call part's args must be an object.")
                    part["args"] = args or {}
                else:
                    part["result"] = p.get("result")
                out.append(part)
            else:
                raise BridgeError("bad_request", "a part's type must be text, image, tool_call or tool_result.")
        return {"role": m["role"], "parts": out}


#: Above the longest prompt Postory sends for one picture (9,494 on 12-03: its 2,000-character ask, 4,000 of skills,
#: 3,000 of the post's words, their framing and its own wording around them); back/local_ai/bridge.py holds the
#: same number, and a test on each side holds them to it. Nothing asked for is ever cut.
IMAGE_PROMPT_MAX = 12000
IMAGE_MAX_REFERENCES = 3
#: A video's prompt and reference photos hold to the picture's limits.
VIDEO_PROMPT_MAX = IMAGE_PROMPT_MAX


class _MediaRequest:
    """What /image and /video share: a provider with the capability, a prompt, its aspect, reference photos and a
    timeout. Any wrong shape is a bad_request."""

    capability, nobody, default_timeout = "", "", 0

    def __init__(self, body, settings):
        try:
            self._read(body, settings)
        except BridgeError:
            raise
        except (TypeError, AttributeError, ValueError, KeyError):
            raise BridgeError("bad_request", "The request does not have the documented shape.")

    def _common(self, body, settings, max_timeout, prompt_max):
        if not isinstance(body, dict):
            raise BridgeError("bad_request", "The body must be a JSON object.")
        able = settings.able(self.capability)
        if not able:
            raise BridgeError("bad_request", self.nobody)
        provider = body.get("provider", able[0])
        if not isinstance(provider, str) or provider not in able:
            raise BridgeError("bad_request", "provider must be one of " + ", ".join(able) + ".")
        self.provider = provider
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > prompt_max:
            raise BridgeError("bad_request", f"prompt must be a string of 1-{prompt_max} characters.")
        self.prompt = prompt.strip()
        images = body.get("images")
        if images is not None and not isinstance(images, list):
            raise BridgeError("bad_request", "images must be a list or null.")
        if len(images or []) > IMAGE_MAX_REFERENCES:
            raise BridgeError("bad_request", f"at most {IMAGE_MAX_REFERENCES} images.")
        parts = [dict(img, type="image") if isinstance(img, dict) else img for img in images or []]
        self.images = Request._message({"role": "user", "parts": parts})["parts"]
        timeout = body.get("timeout")
        if timeout is None:
            timeout = self.default_timeout
        if not _number(timeout) or not math.isfinite(timeout) or timeout <= 0:
            raise BridgeError("bad_request", "timeout must be a positive number of seconds.")
        self.timeout = min(float(timeout), max_timeout)

    @staticmethod
    def _aspect(body, aspects):
        aspect = body.get("aspect") or aspects[0]
        if aspect not in aspects:
            raise BridgeError("bad_request", "aspect must be one of " + ", ".join(aspects) + ".")
        return aspect


class ImageRequest(_MediaRequest):
    """A validated /image request (contract: local_ai/README.md)."""

    capability, nobody, default_timeout = "image", "No provider here draws images.", 240

    def _read(self, body, settings):
        self._common(body, settings, settings.max_timeout, IMAGE_PROMPT_MAX)
        self.aspect = self._aspect(body, settings.spec(self.provider).image_aspects)
        self.tier = settings.image_tier if settings.image_tier in TIERS else "fast"
        self.model = settings.models[self.provider][self.tier]


class VideoRequest(_MediaRequest):
    """A validated /video request (contract: local_ai/README.md). The job writes its clip into ``out_dir``."""

    capability, nobody, default_timeout = "video", "No video provider: no subscription here makes videos.", 900

    def _read(self, body, settings):
        self._common(body, settings, settings.max_video_timeout, VIDEO_PROMPT_MAX)
        spec = settings.spec(self.provider)
        self.aspect = self._aspect(body, spec.video_aspects)
        duration = body.get("duration_s")
        if not isinstance(duration, int) or isinstance(duration, bool) or not 1 <= duration <= spec.video_max_s:
            raise BridgeError("bad_request", f"duration_s must be a whole number of seconds, 1-{spec.video_max_s}.")
        self.duration_s = duration
        # The first image is the clip's opening frame (the rest, none: a frame and reference photos never mix).
        start_frame = body.get("start_frame", False)
        if not isinstance(start_frame, bool):
            raise BridgeError("bad_request", "start_frame must be true or false.")
        if start_frame and len(self.images) != 1:
            raise BridgeError("bad_request", "start_frame needs exactly one image: the opening frame.")
        self.start_frame = start_frame
        self.tier = settings.video_tier if settings.video_tier in TIERS else "fast"
        self.model = settings.models[self.provider][self.tier]
        self.out_dir = None  # set by the job: the private folder its clip is kept in


class Drawn:
    """A picture a provider's image() drew: its PNG bytes and size."""

    def __init__(self, png, width, height, seconds):
        self.png, self.width, self.height, self.seconds = png, width, height, seconds


def to_png(data):
    """A drawn picture in any format Pillow reads (Grok draws JPEG): ``(png bytes, width, height)``; a file that
    is no picture fails the call."""
    import io

    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            out = io.BytesIO()
            img.save(out, "PNG")
            return out.getvalue(), img.width, img.height
    except (UnidentifiedImageError, OSError, ValueError):
        raise BridgeError("failed", "The provider's picture could not be read.")


def fit_inline_images(raws, budget):
    """Pictures a CLI takes only inline (base64 in one argument, which Linux caps at 128 KiB): each re-encoded as
    JPEG, shrunk until all fit ``budget`` bytes of base64 together. ``[(mime, base64)]``; a set that cannot fit at
    a readable size is a bad_request."""
    import io

    from PIL import Image, UnidentifiedImageError

    if not raws:
        return []
    share = budget // len(raws)
    out = []
    for raw in raws:
        try:
            with Image.open(io.BytesIO(raw)) as img:
                img.load()
                img = img.convert("RGB")
                for side, quality in ((1536, 85), (1024, 80), (768, 75), (512, 70), (384, 60)):
                    copy_ = img.copy()
                    copy_.thumbnail((side, side))
                    buf = io.BytesIO()
                    copy_.save(buf, "JPEG", quality=quality)
                    data = base64.b64encode(buf.getvalue()).decode()
                    if len(data) <= share:
                        out.append(("image/jpeg", data))
                        break
                else:
                    raise BridgeError("bad_request", "Too many pictures for this subscription in one message.")
        except (UnidentifiedImageError, OSError, ValueError):
            raise BridgeError("bad_request", "A picture could not be read.")
    return out


# ---------------------------------------------------------------- transcript

NOTES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes")
_notes = {}


def environment_note(provider):
    """notes/environment.md, plus notes/environment-<provider>.md when it exists: where the model runs."""
    if provider not in _notes:
        parts = []
        for name in ("environment.md", f"environment-{provider}.md"):
            path = os.path.join(NOTES, name)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    parts.append(f.read().strip())
        _notes[provider] = "\n".join(parts)
    return _notes[provider]


def with_environment(system, provider):
    """The caller's system prompt first (it rules), then the environment note."""
    return (system or "You are a helpful assistant.").rstrip() + "\n\n" + environment_note(provider)


def needs_transcript(messages):
    if len(messages) > 1 or messages[0]["role"] != "user":
        return True
    return any(p["type"] in ("tool_call", "tool_result") for p in messages[0]["parts"])


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def transcript(messages, image_marker):
    """Render the messages as an ordered list of ("text", str) and ("image", part) pieces.

    A lone user message passes as it is; a history becomes a tagged transcript (a CLI takes one user turn).
    image_marker(n) gives the text that stands for the n-th image (1-based), or None to send the image inline.
    """
    pieces = []
    images = 0

    def text(s):
        if pieces and pieces[-1][0] == "text":
            pieces[-1] = ("text", pieces[-1][1] + s)
        else:
            pieces.append(("text", s))

    def image(p):
        nonlocal images
        images += 1
        marker = image_marker(images)
        if marker:
            text(marker)
        pieces.append(("image", p))

    if not needs_transcript(messages):
        for p in messages[0]["parts"]:
            text(p["text"]) if p["type"] == "text" else image(p)
        return pieces
    for m in messages:
        who = "[user]" if m["role"] == "user" else "[assistant]"
        text(("\n\n" if pieces else "") + who + "\n")
        for p in m["parts"]:
            if p["type"] == "text":
                text(p["text"] + "\n")
            elif p["type"] == "image":
                image(p)
                text("\n")
            elif p["type"] == "tool_call":
                text(f"[assistant called tool {p['name']} (call {p['id']})] {_dump(p['args'])}\n")
            elif p["type"] == "tool_result":
                text(f"[tool {p['name']} returned (call {p['id']})] {_dump(p['result'])}\n")
    return pieces


# ---------------------------------------------------------------- schemas

_DROP = ("default", "examples", "$schema", "$id", "readOnly", "writeOnly", "deprecated", "discriminator",
         "propertyNames", "patternProperties", "unevaluatedProperties", "contentMediaType", "contentEncoding")


class NotStrict(Exception):
    """The schema holds a shape OpenAI's strict structured output cannot take (a free-form map)."""


def _nullable(s):
    s = dict(s)
    if "$ref" in s or "allOf" in s:
        return {"anyOf": [s, {"type": "null"}]}
    if "anyOf" in s:
        if not any(x.get("type") == "null" for x in s["anyOf"]):
            s["anyOf"] = s["anyOf"] + [{"type": "null"}]
        return s
    t = s.get("type")
    if isinstance(t, str) and t != "null":
        s["type"] = [t, "null"]
    elif isinstance(t, list) and "null" not in t:
        s["type"] = t + ["null"]
    elif t is None:
        return {"anyOf": [s, {"type": "null"}]}
    if "enum" in s and None not in s["enum"]:
        s["enum"] = s["enum"] + [None]
    return s


def strict_schema(schema):
    """OpenAI strict form: every object closed, every property required (an optional one nullable)."""

    def walk(s):
        if isinstance(s, list):
            return [walk(x) for x in s]
        if not isinstance(s, dict):
            return s
        s = {k: v for k, v in s.items() if k not in _DROP}
        if "const" in s:
            s["enum"] = [s.pop("const")]
        if "oneOf" in s:
            s["anyOf"] = s.pop("oneOf")
        for key in ("anyOf", "allOf", "prefixItems"):
            if key in s:
                s[key] = walk(s[key])
        if "items" in s:
            s["items"] = walk(s["items"])
        for key in ("$defs", "definitions"):
            if key in s:
                s[key] = {k: walk(v) for k, v in s[key].items()}
        is_object = s.get("type") == "object" or (isinstance(s.get("type"), list) and "object" in s["type"]) \
            or "properties" in s
        if is_object:
            extra = s.get("additionalProperties")
            if extra not in (None, False):
                raise NotStrict()
            props = s.get("properties") or {}
            required = set(s.get("required") or [])
            s["properties"] = {k: (walk(v) if k in required else _nullable(walk(v))) for k, v in props.items()}
            s["required"] = list(props)
            s["additionalProperties"] = False
        return s

    root = walk(schema)
    if root.get("type") != "object" or "anyOf" in root:
        defs = {k: root.pop(k) for k in ("$defs", "definitions") if k in root}
        return dict({"type": "object", "properties": {"value": root}, "required": ["value"],
                     "additionalProperties": False}, **defs), True
    return root, False


def schema_validator(schema):
    """Use the schema's declared draft (2020-12 by default), with its complete original semantics."""
    cls = validator_for(schema)
    cls.check_schema(schema)
    return cls(schema)


NULL_REPAIR_MAX_VALIDATIONS = 256


def drop_null_optionals(value, schema, root=None, check=None):
    """Normalize synthetic nulls forwards, never by enumerating field-removal subsets.

    Valid original values stay untouched. Each union alternative gets one independent normalization;
    choose its valid candidate with the fewest removals. Required nulls are restored in their own scope.
    A shared 256-validation budget bounds nested alternatives, and the request checks cancellation and
    deadline throughout. The caller still validates the result against the complete original schema.
    """
    check = check or (lambda: None)
    check()
    root_schema = root if root is not None else schema
    validator = schema_validator(root_schema)
    remaining = NULL_REPAIR_MAX_VALIDATIONS
    absent = object()

    def errors_for(node, scope):
        nonlocal remaining
        check()
        if remaining <= 0:
            raise BridgeError("failed", "The structured answer exceeded the normalization budget.")
        remaining -= 1
        errors = []
        # descend retains the original validator's ref resolver, including escaped local JSON pointers.
        found = validator.iter_errors(node) if scope is root_schema else validator.descend(node, scope)
        for error in found:
            check()
            errors.append(error)
        check()
        return errors

    def at(node, path):
        for part in path:
            check()
            try:
                node = node[part]
            except (KeyError, IndexError, TypeError):
                return absent
        return node

    def put(node, path, replacement):
        if not path:
            return replacement
        parent = at(node, path[:-1])
        if isinstance(parent, (dict, list)):
            parent[path[-1]] = replacement
        return node

    def removed_nulls(before, after):
        check()
        if isinstance(before, dict) and isinstance(after, dict):
            return sum(1 if child is None and key not in after else
                       removed_nulls(child, after[key]) if key in after else 0
                       for key, child in before.items())
        if isinstance(before, list) and isinstance(after, list):
            return sum(removed_nulls(a, b) for a, b in zip(before, after))
        return 0

    def restore_required(node, original, errors):
        restored = False
        for error in errors:
            check()
            if error.validator not in ("required", "dependentRequired"):
                continue
            path = tuple(error.path)
            before, after = at(original, path), at(node, path)
            if not isinstance(before, dict) or not isinstance(after, dict):
                continue
            required = error.validator_value if error.validator == "required" else [
                name for trigger, names in error.validator_value.items() if trigger in after for name in names]
            for name in required:
                check()
                if name not in after and before.get(name, absent) is None:
                    after[name] = None
                    restored = True
        return restored

    def normalize(node, scope):
        check()
        errors = errors_for(node, scope)
        if not errors:
            return node, True
        out = copy.deepcopy(node)
        check()
        for error in errors:
            check()
            path = tuple(error.path)
            current = at(out, path)
            if current is absent:
                continue
            if error.instance is None and path:
                parent = at(out, path[:-1])
                if isinstance(parent, dict) and parent.get(path[-1], absent) is None:
                    del parent[path[-1]]
            elif error.validator in ("anyOf", "oneOf"):
                best, fewest = absent, None
                for option in error.validator_value:
                    check()
                    candidate, valid = normalize(current, option)
                    if valid:
                        count = removed_nulls(current, candidate)
                        if fewest is None or count < fewest:
                            best, fewest = candidate, count
                if best is not absent:
                    out = put(out, path, best)
        errors = errors_for(out, scope)
        if restore_required(out, node, errors):
            errors = errors_for(out, scope)
        return out, not errors

    return normalize(value, schema)[0]


def parse_json_text(text, invalid=None):
    """The JSON object a model wrote, with or without a code fence around it."""
    s = (text or "").strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, re.S)
    if m:
        s = m.group(1)
    try:
        return json.loads(s)
    except ValueError:
        start, end = s.find("{"), s.rfind("}")
        if 0 <= start < end:
            try:
                return json.loads(s[start:end + 1])
            except ValueError:
                pass
    return invalid


def stub_tools(tools):
    """The MCP tool list the stub offers (it never runs one)."""
    return [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]} for t in tools]


# ---------------------------------------------------------------- work dir and process


class WorkDir:
    """A throwaway private directory per call: files the bridge hands the CLI, and an empty cwd for it."""

    def __init__(self, base=None):
        self.path = tempfile.mkdtemp(prefix="ai-bridge-", dir=base)
        os.chmod(self.path, 0o700)
        self.cwd = os.path.join(self.path, "cwd")
        self.tmp = os.path.join(self.path, "tmp")
        os.mkdir(self.cwd, 0o700)
        os.mkdir(self.tmp, 0o700)

    def write(self, name, data):
        path = os.path.join(self.path, name)
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(path, mode) as f:
            f.write(data)
        return path

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)


class Timeout(Exception):
    pass


class ClientGone(Exception):
    pass


class Process:
    """One CLI run in its own process group: stdout read line by line, the whole group killed at the end."""

    def __init__(self, argv, env, cwd, stdin=b"", deadline=None, client_gone=None):
        self.deadline = deadline
        self.client_gone = client_gone or (lambda: False)
        self.killed = False
        self._check()
        try:
            self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      cwd=cwd, env=env, start_new_session=True)
        except (FileNotFoundError, PermissionError) as exc:
            raise BridgeError("unavailable", f"The {os.path.basename(argv[0])} CLI is not installed.") from exc
        self.stderr = bytearray()
        if stdin is not None:
            threading.Thread(target=self._feed, args=(stdin,), daemon=True).start()
        self._drainer = threading.Thread(target=self._drain, daemon=True)
        self._drainer.start()
        self._buf = b""

    def _feed(self, data):
        try:
            if data:
                self.p.stdin.write(data)
            self.p.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass

    def _drain(self):
        # Kept only to tell failures apart; never logged (it may echo a prompt).
        try:
            for chunk in iter(lambda: self.p.stderr.read(4096), b""):
                if len(self.stderr) < 65536:
                    self.stderr.extend(chunk)
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.p.stderr.close()
            except OSError:
                pass

    def _check(self):
        if self.client_gone():
            if hasattr(self, "p"):
                self.kill()
            raise ClientGone()
        if self.deadline and time.monotonic() >= self.deadline:
            if hasattr(self, "p"):
                self.kill()
            raise Timeout()

    def lines(self):
        fd = self.p.stdout.fileno()
        while True:
            while b"\n" in self._buf:
                self._check()
                line, self._buf = self._buf.split(b"\n", 1)
                yield line.decode("utf-8", "replace")
            self._check()
            wait = min(.05, max(0, self.deadline - time.monotonic())) if self.deadline else .05
            ready, _, _ = select.select([fd], [], [], wait)
            if not ready:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                if self._buf:
                    self._check()
                    line, self._buf = self._buf, b""
                    yield line.decode("utf-8", "replace")
                return
            self._buf += chunk

    def events(self):
        for line in self.lines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue

    def kill(self):
        self.killed = True
        try:
            os.killpg(self.p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def close(self):
        """Wait briefly for a natural exit, then kill the group either way (its MCP stub too)."""
        grace = min(2, max(0, self.deadline - time.monotonic())) if self.deadline else 2
        if self.killed or self.client_gone():
            grace = 0
        try:
            self.p.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            pass
        self.kill()
        # stderr is whole only once its reader ends (3 of 25 grok runs read it empty, a spent plan's 402
        # read as a plain failure)
        self._drainer.join(timeout=1)
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        # stdout is read here; stderr belongs to the drain thread, which ends at EOF (closing it here could
        # block on that thread's read while a stray process still holds the pipe).
        try:
            self.p.stdout.close()
        except OSError:
            pass

    @property
    def returncode(self):
        return self.p.poll()


def stub_command(tools_file):
    return [sys.executable, STUB, tools_file]


class Call:
    """What a provider call needs from the HTTP side: a deadline, a disconnect probe and an emit for deltas."""

    def __init__(self, timeout, client_gone=None, emit=None):
        self.started = time.monotonic()
        self.deadline = self.started + timeout
        self.timeout = timeout
        self.client_gone = client_gone or (lambda: False)
        self.emit = emit or (lambda obj: None)

    def check(self):
        if self.client_gone():
            raise ClientGone()
        if self.remaining() <= 0:
            raise BridgeError("failed", f"The request did not finish within {self.timeout:g} s.")

    def remaining(self):
        return max(0.0, self.deadline - time.monotonic())


def require_subscription(board, provider, call):
    call.check()
    status = board.get(provider, call=call)
    call.check()
    if status["state"] != "ready":
        raise BridgeError(status["state"], status["detail"] or f"The {provider} subscription is not ready.",
                          status.get("resets_at"))
