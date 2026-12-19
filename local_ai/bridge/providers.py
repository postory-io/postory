"""The provider registry: every subscription CLI the bridge drives, each by the SPEC its own module declares.

A new provider is one module here (``<name>.py``: its ``SPEC`` and the functions its capabilities name) and its
name in ``MODULES``; settings, routes, status, sign-in, slots, the environment a CLI gets and the login homes on a fresh
volume all follow from the SPEC. This module imports no other bridge module at load: provider modules import it
for ``Spec``, and ``common`` reads the registry only when first asked (``common.registry()``).
"""
import importlib
from dataclasses import dataclass, field

#: What a provider can do; each needs its module function (chat -> generate, search, image, video).
CAPABILITIES = ("chat", "search", "image", "video")
FUNCTIONS = {"chat": "generate", "search": "search", "image": "image", "video": "video"}
TIERS = ("writing", "chat", "fast")

#: The provider modules, in the order the bridge lists them (and an /image request without a provider picks the
#: first that draws).
MODULES = ("claude", "codex", "grok", "gemini")


@dataclass(frozen=True)
class Signin:
    """How the app signs a subscription in and out with its CLI (``login.py``)."""

    args: tuple                   # after the CLI's command
    host: str                     # the sign-in link's host
    pastes_code: bool = False     # the provider's page gives a code the person pastes back
    shows_code: bool = False      # the CLI prints a one-time code the person enters on the page
    answers: tuple = ()           # ((words the CLI prints, keys to send), …), each answered once
    refused: str = ""             # the CLI's own words for a refused pasted code, where it then does not end
    keeps: tuple = ()             # files a finished sign-in leaves: signed in in a throwaway home, these copied out
    home: str = ""                # the auth_env variable naming that home
    exits: bool = True            # the CLI ends once signed in (else its kept files say so)
    logout: tuple = ()            # after the CLI's command; none: signing out removes ``keeps`` from ``home``


@dataclass(frozen=True)
class Spec:
    name: str                     # the provider's id on the wire (``"provider": …``) and its module's name
    display: str                  # its name for people (logs, docs)
    signin: Signin                # its sign-in from the app
    models: dict                  # tier -> the model it runs (``LOCAL_AI_MODEL_<NAME>_<TIER>`` overrides)
    writers: dict = field(default_factory=dict)   # writer -> the model a request naming it writes with
    capabilities: frozenset = frozenset({"chat"})
    image_aspects: tuple = ()     # the shapes /image draws on it
    video_aspects: tuple = ()     # the shapes /video makes on it
    video_max_s: int = 0          # the longest clip /video asks of it
    overhead: int = 0             # tokens its CLI adds to a prompt (``LOCAL_AI_OVERHEAD_<NAME>`` overrides)
    reads_limits: bool = False    # its own status check sees the usage limit (a ready check clears a seen one)
    auth_env: dict = field(default_factory=dict)  # login-home variable -> its path in the bridge image
    bin: str = ""                 # the CLI's command (``LOCAL_AI_<NAME>_BIN`` overrides); the name when empty
    settings: object = None       # environ -> {attribute: value}: the provider's own Settings attributes

    @property
    def command(self):
        return self.bin or self.name


def _checked(module, name):
    spec = getattr(module, "SPEC", None)
    if not isinstance(spec, Spec) or spec.name != name:
        raise RuntimeError(f"bridge/{name}.py must declare SPEC = Spec(name={name!r}, …).")
    unknown = set(spec.capabilities) - set(CAPABILITIES)
    if unknown:
        raise RuntimeError(f"{name}: unknown capabilities {sorted(unknown)}.")
    if set(spec.models) != set(TIERS):
        raise RuntimeError(f"{name}: models must name every tier {TIERS}.")
    for cap in ("check", *(FUNCTIONS[c] for c in spec.capabilities)):
        if not callable(getattr(module, cap, None)):
            raise RuntimeError(f"{name}: a {cap}() function is missing.")
    if "image" in spec.capabilities and not spec.image_aspects:
        raise RuntimeError(f"{name}: draws images but names no image_aspects.")
    if "video" in spec.capabilities and not (spec.video_aspects and spec.video_max_s > 0):
        raise RuntimeError(f"{name}: makes videos but names no video_aspects or video_max_s.")
    return module


def load(package=__package__):
    """``{name: module}`` for every registered provider, in MODULES order, each module's SPEC checked."""
    return {name: _checked(importlib.import_module(f"{package}.{name}"), name) for name in MODULES}
