"""How a capability and its refusal read, in each interface language.

One table for every surface: the server's ``capability_unsupported`` refusal
(``capability_gate``), the composer's tooltips and toasts (served in
``GET /api/networks`` as ``capabilities_copy``), MCP and Studio. A sentence is
built from a state's template and the capability's words, with the network's
name (``NetworkProvider.network_name``) — no surface keeps its own wording.

The words themselves are ``app/locales/<code>.json``: ``capability.<name>.label`` and ``.noun``, ``state.<state>``.

* ``label`` — the capability standing alone ("First comment"), a control's name;
* ``noun`` — the capability inside a sentence ("a first comment"), after "doesn't allow",
  "no permite" or "nicht möglich:" (a noun phrase or an infinitive).

A template's placeholders: ``{network}``, ``{label}``, ``{noun}``. ``available``
has no sentence: nothing is refused.
"""

from __future__ import annotations

from dataclasses import fields

from app.locales import InterfaceLocale, in_every_locale
from app.services.networks.base import Capabilities, CapState

CAPABILITY_NAMES: tuple[str, ...] = tuple(f.name for f in fields(Capabilities))

#: Each capability's words: ``{name: {"label": {locale: text}, "noun": {locale: text}}}``.
CAPABILITY_COPY: dict[str, dict[str, dict[str, str]]] = {
    name: {form: in_every_locale(f"capability.{name}.{form}") for form in ("label", "noun")} for name in CAPABILITY_NAMES
}

#: Each refused state's sentence: ``{state: {locale: template}}``.
STATE_COPY: dict[str, dict[str, str]] = {
    state: in_every_locale(f"state.{state}") for state in ("unsupported", "not_available_yet", "needs_reconnect")
}


def capability_reason(name: str, state: CapState, network: str, locale: InterfaceLocale = "en") -> str | None:
    """Why ``name`` is refused on ``network`` in ``state``; None when it is available."""
    template = STATE_COPY.get(state, {}).get(locale)
    if template is None:
        return None
    words = CAPABILITY_COPY[name]
    return template.format(network=network, **{key: forms.get(locale, forms["en"]) for key, forms in words.items()})


def capabilities_copy() -> dict:
    """The table as ``GET /api/networks`` serves it (``capabilities_copy``)."""
    return {
        "capabilities": {name: CAPABILITY_COPY[name] for name in CAPABILITY_NAMES},
        "states": dict(STATE_COPY),
    }
