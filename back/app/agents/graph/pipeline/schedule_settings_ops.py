"""The SCHEDULE op that sets a board post's network settings as its card's settings strip does.

``set_settings {settings: [{key, value, value_quote, generate, connection_ids | network, accounts_quote,
every_account}]}`` — a mixin of ``schedule_ops._Run``, run by ``SetupOps.run_setup`` (its post resolution and
holds, ``_setup_set_settings``). Code is the authorization:

* **accounts** (D7): an account named (``nameable_accounts``); a network named alone takes the post's accounts on
  it — every one for an account-neutral setting (the reply names them), one for an account-bound value (an X
  community, a Pinterest board, a Discord channel: several there and no "both" or handle → ``needs_account``); a network the post
  does not go to adds the user's one account there to the post first, in the same all-or-nothing write
  (several → ``needs_account``; none connected → how to connect). No account and no network: the post's
  accounts whose network has that key.
* **the key** must be in that account's network schema (``unknown_setting``); its ``x-postory-requires`` must hold on the post as the change leaves it
  (``requires_unmet``: ghost on a thread or with media is the Threads gate's own refusal).
* **the value**: the user's words this turn (``value_quote``, ``turn_quotes.quoted_this_turn``) — a declaration
  (``schedule_settings.DECLARATIONS``, an account's own choice — a Pinterest board, a Discord channel — with several) from this turn's words or an answer only,
  never inferred (D6); a value the agent wrote (``generate=true``, ``schedule_settings.fill_generated``) only
  for a title, tags or a Threads topic. An X community id is read from the link's path or a bare id (URL
  structure): a name alone asks for the link. It passes ``merge_platform_settings`` (the network's model) here,
  each change on its own (``settings_invalid`` with field errors: one replan, ``schedule_settings``), then the
  whole change is written through ``card_change`` with the undo record (``SetupOps._apply``).

Changes that pass are written; one refused holds the post (its later ops skipped, D4). The reply: one line per
change per account, from the result codes (:func:`settings_line`).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Mapping, Optional

from app.agents.graph.pipeline import schedule_settings as specs
from app.agents.shared.networks import canonical_platform
from app.services.networks.settings_models import VIDEO

logger = logging.getLogger(__name__)

SETTINGS_OPS = ("set_settings",)
#: Most settings one op changes.
MAX_CHANGES = 12
#: The keys the card also keeps as the post's own columns for its main account (``UpdateSessionPostRequest``).
_LEGACY_KEYS = ("topic_tag", "community_id", "share_with_followers", "is_ghost")
_MISSING = object()
_COMMUNITY_PATH = re.compile(r"(?:^|/)communities/(\d{3,30})(?:[/?#]|$)")
_BARE_ID = re.compile(r"^\d{3,30}$")
#: The schema requirements a gate over the whole post checks (a ghost post: one part, no media).
_POST_GATES = ("single_part", "no_media")


def community_id_from(*texts: Any) -> Optional[str]:
    """An X community's id from a link's path (``…/communities/<id>``) or a bare id, else None."""
    for text in texts:
        s = str(text or "").strip().strip("\"'<>")
        if _BARE_ID.match(s):
            return s
        for token in s.split():
            if found := _COMMUNITY_PATH.search(token.strip("\"'<>()")):
                return found.group(1)
    return None


def parsed_value(raw: str) -> Any:
    """A change's ``value`` read from its JSON; text that is none is that text; :data:`_MISSING` for none."""
    if not raw:
        return _MISSING
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def _typed(platform: str, key: str, value: Any, raw: str) -> Any:
    """A text field's value as text ("123" stays a title, never the number 123)."""
    spec = specs._plain_spec(specs.field_specs(platform).get(key) or {})
    if spec.get("type") == "string" and "enum" not in spec and value is not None and not isinstance(value, str):
        return raw
    return value


def typed_value(platform: str, key: str, raw: str) -> Any:
    """A change's ``value`` as its network's field takes it; None clears it (empty or null)."""
    value = parsed_value(raw)
    return None if value is _MISSING else _typed(platform, key, value, raw)


def _linked(platform: str, a: str, b: str) -> bool:
    """One field requires the other (``x-postory-requires`` "reply_gate=custom"): checked together."""
    fields = specs.field_specs(platform)

    def needs(x: str, y: str) -> bool:
        return any(str(r).split("=")[0] == y for r in (fields.get(x) or {}).get(specs.REQUIRES) or [])

    return a != b and (needs(a, b) or needs(b, a))


def _companions(op: Any, change: Any, platform: str) -> dict:
    """The values of the op's other changes linked to ``change``'s field (:func:`_linked`), merged with it: a
    Bluesky custom reply gate needs its groups in the same merge, and its groups are dropped without the gate, so
    one at a time neither ever passes ("only my followers can reply")."""
    out = {}
    for other in op.settings[:MAX_CHANGES]:
        if other is change or other.generate or not _linked(platform, change.key, other.key):
            continue
        raw = parsed_value(other.value)
        if raw is not _MISSING:
            out[other.key] = _typed(platform, other.key, raw, other.value)
    return out


class SettingsOps:
    """``set_settings`` (module docstring)."""

    def run_settings(self, op) -> None:
        """Its post as a setup op's (``SetupOps.run_setup``: the board's; a calendar line's board post, the
        calendar post opened onto the board first when it is not there, ``SetupOps.setup_board``; one
        a refused setup op holds is skipped), then :meth:`_setup_set_settings`. The accounts are each change's own
        (``_targets``)."""
        from app.agents.graph.pipeline import schedule_ops as ops

        target = ops.resolve_target(self.state, op)
        if target is None:
            self.add(ops._result(op.action, "unknown_post", params={"list": op.list, "position": op.position}))
            return
        where, entry = target
        if self.held_by_setup(op, where, entry):
            return
        entry = self.setup_board(op, where, entry)
        if entry is None:
            return
        logger.info("[GRAPH:schedule] set_settings on post %s: %s", entry.get("id"),
                    [(c.key, c.value, c.value_quote, c.generate, c.connection_ids, c.network) for c in op.settings])
        self._setup_set_settings(op, entry)

    def _setup_set_settings(self, op, entry: dict) -> None:
        from app.agents.tools.post_limits import card_account_ids

        current = card_account_ids(self.state, entry)
        sim = {str(k): dict(v) for k, v in (entry.get("per_connection_settings") or {}).items() if isinstance(v, Mapping)}
        updates: dict[str, dict] = {}
        added: list[str] = []
        lines: list[tuple[str, Any, Optional[dict]]] = []  # (key, change, ok result) in order
        refused = False
        if not op.settings:
            self._refuse(op, entry, "settings_unnamed")
            return
        for change in op.settings[:MAX_CHANGES]:
            outcome = self._one(op, entry, change, current, sim, updates, added)
            if outcome.get("ok") is False:
                refused = True
                self._refuse(op, entry, outcome["code"], connection_ids=outcome.get("connection_ids") or [],
                             params=outcome.get("params") or {})
            else:
                lines.append((change.key, change, outcome))
        gated = self._requires(op, entry, sim, lines)
        if gated:
            refused = True
            lines = [line for line in lines if id(line) not in gated]
            updates = {}
            for key, _change, result in lines:
                if result.get("code") == "setting_set":
                    for cid in result["connection_ids"]:
                        updates.setdefault(cid, {})[key] = (sim.get(cid) or {}).get(key)
            added = [a for a in added if a in updates]
        if refused:
            self.held_posts.add(str(entry.get("id")))
        writes = [ln for ln in lines if ln[2].get("code") == "setting_set"]
        if writes and updates:
            if self._write(op, entry, current, updates, added) is None:
                return
            self._move_covers(entry, writes)
        for _key, _change, result in lines:
            self._done(op.action, result["code"], session_post_id=str(entry.get("id")),
                       connection_ids=result["connection_ids"], params=result["params"])

    # -- one change ------------------------------------------------------------------------------
    def _one(self, op, entry, change, current, sim, updates, added) -> dict:
        from app.agents.shared.connected_accounts import connected_accounts

        net_of = {str(a["id"]): canonical_platform(a.get("platform")) for a in connected_accounts(self.state)}
        key = change.key
        targets = self._targets(op, change, current, net_of)
        if targets.get("ok") is False:
            return targets
        cids = targets["ids"]
        for cid in cids:
            platform = net_of.get(cid) or ""
            if key not in specs.field_specs(platform):
                return {"ok": False, "code": "unknown_setting", "connection_ids": [cid],
                        "params": {"key": key, "network": platform, "value": change.value}}
        platform = net_of.get(cids[0]) or ""
        value = self._value(change, platform, cids, entry)
        if isinstance(value, dict) and value.get("ok") is False:
            return {**value, "connection_ids": value.get("connection_ids") or cids}
        from app.services.post_variants import merge_platform_settings

        for cid in cids:
            p = net_of.get(cid) or ""
            if key == specs.choice_key(p) and value is not None:
                value = self._choice_named(cid, value)
                if bad := self._choice_check(cid, p, key, value):
                    return bad
            try:
                own = {**_companions(op, change, p), key: _typed(p, key, value, change.value)}
                sim.update(merge_platform_settings(sim, {cid: own}, platforms={cid: p}))
            except Exception as exc:  # noqa: BLE001 — a 422 CodedHTTPException is the model's refusal
                fields = dict(getattr(exc, "fields", None) or {})
                if getattr(exc, "status_code", None) != 422:
                    raise
                return {"ok": False, "code": "settings_invalid", "connection_ids": [cid],
                        "params": {"key": key, "network": p, "value": change.value, "fields": fields}}
        stored = (sim.get(cids[0]) or {}).get(key, specs.default(platform, key))
        cover = (getattr(self, "_covers", None) or {}).get(id(change))
        shown = {"cover": cover.shown} if cover is not None else {}
        if change.shortened and isinstance(stored, str) and stored:
            shown["shortened"] = True  # said for a title the network limits (``settings_line``)
        before = [c for c in cids if self._current(entry, c, key, net_of.get(c)) == stored]
        if len(before) == len(cids) and not [c for c in cids if c not in current]:
            return {"ok": True, "code": "setting_unchanged", "connection_ids": cids,
                    "params": {"key": key, "network": platform, "value": stored, **shown}}
        for cid in cids:
            updates.setdefault(cid, {})[key] = (sim.get(cid) or {}).get(key)
            if cid not in current and cid not in added:
                added.append(cid)
        return {"ok": True, "code": "setting_set", "connection_ids": cids,
                "params": {"key": key, "network": platform, "value": stored, "generated": bool(change.generate),
                           "added": [c for c in cids if c not in current], **shown,
                           **({"move": cover.move} if cover is not None and cover.move else {})}}

    def _move_covers(self, entry: dict, writes: list) -> None:
        """A cover taken from the post's own media comes off its shared media once written (
        ``settings_cover.move_off_post``); its line says whether it did."""
        from app.agents.graph.pipeline import settings_cover

        for _key, _change, result in writes:
            move = result["params"].pop("move", None)
            if move:
                result["params"]["moved"] = settings_cover.move_off_post(self.db, self.user, self.state, entry, move)

    def _current(self, entry: Mapping, cid: str, key: str, platform: Optional[str]) -> Any:
        stored = (entry.get("per_connection_settings") or {}).get(cid) or {}
        if isinstance(stored, Mapping) and key in stored:
            return stored[key]
        if key in _LEGACY_KEYS and str(entry.get("social_connection_id") or "") == cid and entry.get(key) is not None:
            return entry.get(key)
        return self._starts_at(cid, platform, key)

    def _starts_at(self, cid: str, platform: Optional[str], key: str) -> Any:
        """What a setting the post leaves unset goes out with: the account's last choice for one that
        remembers it (TikTok's audience, ``services/publish/remembered``), else the network's default."""
        import uuid as uuid_mod

        from app.models.social_connection import SocialConnection
        from app.services.publish.remembered import last_choices

        provider = specs.provider(platform)
        if provider is not None and key in provider.remembered_keys():
            conn = self.db.get(SocialConnection, uuid_mod.UUID(str(cid)))
            last = last_choices(self.db, conn) if conn is not None else {}
            if key in last:
                return last[key]
        return specs.default(platform, key)

    def _targets(self, op, change, current: list[str], net_of: dict) -> dict:
        """The accounts a change acts on (module docstring, D7), or its refusal / question."""
        from app.agents.graph.pipeline.op_accounts import _users_pick, nameable_accounts
        from app.agents.shared.connected_accounts import connected_accounts
        from app.agents.shared.turn_quotes import quoted_this_turn

        key = change.key
        ids = [str(i) for i in (change.connection_ids or op.connection_ids or [])]
        network = canonical_platform(change.network or op.network or None)
        quote = change.accounts_quote or op.accounts_quote
        every = (change.every_account or op.every_account) and bool(quote) and \
            quoted_this_turn(self.state, quote, asked_ok=True, chat_ok=True)
        if ids:
            if not all(i in nameable_accounts(self.state) and i in net_of for i in ids):
                return {"ok": False, "code": "unknown_account", "connection_ids": []}
        elif network:
            on = [c for c, n in net_of.items() if n == network]
            if not on:
                return {"ok": False, "code": "needs_account", "params": {"network": network, "handles": [], "key": key}}
            on_post = [c for c in current if c in on]
            ids = on if every and len(on_post) < 2 else (on_post or on)
        else:
            ids = [c for c in current if key in specs.field_specs(net_of.get(c))]
            if not ids:
                nets = [n for n in dict.fromkeys(net_of.values()) if n and key in specs.field_specs(n)]
                if len(nets) != 1:
                    return {"ok": False, "code": "unknown_setting", "connection_ids": [],
                            "params": {"key": key, "network": "", "value": change.value}}
                ids = [c for c, n in net_of.items() if n == nets[0]]
        picked = every or _users_pick(self.state, ids, quote, False, connected_accounts(self.state))
        for net in dict.fromkeys(net_of.get(i) for i in ids):
            group = [i for i in ids if net_of.get(i) == net]
            new = [i for i in group if i not in current]
            if len(group) < 2 or picked:
                continue
            if (new and len(new) == len(group)) or specs.account_bound(net, key):
                handles = [str(a.get("username") or "") for a in connected_accounts(self.state)
                           if str(a.get("id")) in group]
                return {"ok": False, "code": "needs_account", "connection_ids": group,
                        "params": {"network": net, "handles": handles, "key": key}}
        return {"ids": list(dict.fromkeys(ids))}

    def _value(self, change, platform: str, cids: list[str], entry: Optional[dict] = None) -> Any:
        """The value to store, or a refusal dict (D5, D6). A video's cover is its structured reference resolved
        to a library file (``settings_cover.resolve``), kept for the change's reply line."""
        from app.agents.graph.pipeline import settings_cover
        from app.agents.shared.turn_quotes import quoted_this_turn

        key = change.key
        declaration = specs.is_declaration(platform, key) or (
            key == specs.choice_key(platform) and self._several_choices(cids))
        parsed = parsed_value(change.value)
        cover = settings_cover.is_cover(platform, key)
        base = {"key": key, "network": platform}
        if change.generate:
            if not specs.generatable(platform, key):
                return {"ok": False, "code": "not_generatable", "params": base}
            if parsed is _MISSING or parsed in (None, "", []):
                return {"ok": False, "code": "not_generated", "params": base}
            return parsed
        if parsed is _MISSING:
            if key == specs.choice_key(platform) and (one := self._only_choice(cids)):
                return one
            if cover:
                return {"ok": False, "code": "cover_needs_file", "params": base}
            code = "needs_community_link" if key == "community_id" else "needs_value"
            return {"ok": False, "code": code, "params": {**base, "declaration": declaration}}
        if not quoted_this_turn(self.state, change.value_quote, asked_ok=True, chat_ok=not declaration):
            return {"ok": False, "code": "needs_value", "params": {**base, "declaration": declaration}}
        if cover:
            found = settings_cover.resolve(self.db, self.user, self.state, entry, parsed, platform)
            if isinstance(found, dict):
                return {**found, "params": {**base, **found["params"]}}
            self._covers = {**(getattr(self, "_covers", None) or {}), id(change): found}
            return found.asset_id
        if key == "community_id" and parsed is not None:
            found = community_id_from(parsed, change.value_quote)
            if found is None:
                return {"ok": False, "code": "needs_community_link", "params": base}
            return found
        return parsed

    # -- an account's own choices: Pinterest boards, Discord channels -----------------------------
    def _choices(self, cid: str) -> Optional[list[dict]]:
        try:
            return specs.choices_of(self.state, cid)
        except Exception:  # noqa: BLE001
            logger.warning("[GRAPH:settings] choices of %s unread", cid, exc_info=True)
            return None

    def _several_choices(self, cids: list[str]) -> bool:
        return any(len(self._choices(c) or []) > 1 for c in cids)

    def _only_choice(self, cids: list[str]) -> Optional[str]:
        choices = [self._choices(c) or [] for c in cids]
        return str(choices[0][0]["value"]) if choices and all(len(c) == 1 for c in choices) else None

    def _choice_named(self, cid: str, value: Any) -> Any:
        """A choice given by its name (a post made in the same call has none read for the agent yet) is the
        account's one choice of that name, matched against those its network lists, a Discord channel's "#"
        aside; else ``value`` as given."""
        def plain(name: Any) -> str:
            return " ".join(str(name or "").split()).casefold().removeprefix("#")

        choices = self._choices(cid) or []
        if str(value) in {str(c.get("value")) for c in choices}:
            return value
        named = [c for c in choices if plain(c.get("label")) == plain(value)]
        return str(named[0]["value"]) if len(named) == 1 else value

    def _choice_check(self, cid: str, platform: str, key: str, value: Any) -> Optional[dict]:
        choices, params = self._choices(cid), {"key": key, "network": platform}
        if choices is None:
            return {"ok": False, "code": "choices_unread", "connection_ids": [cid], "params": params}
        if str(value) not in {str(c.get("value")) for c in choices}:
            return {"ok": False, "code": "unknown_choice", "connection_ids": [cid],
                    "params": {**params, "choices": [str(c.get("label")) for c in choices]}}
        return None

    # -- requires --------------------------------------------------------------------------------
    def _requires(self, op, entry: Mapping, sim: dict, lines: list) -> set:
        """``x-postory-requires`` over the post as the change leaves it: each line whose field's requirement
        fails is refused (``requires_unmet``); ``id()`` of those lines."""
        from app.agents.shared.connected_accounts import connected_accounts

        net_of = {str(a["id"]): canonical_platform(a.get("platform")) for a in connected_accounts(self.state)}
        failed: set = set()
        for line in lines:
            key, _change, result = line
            if result.get("code") != "setting_set":
                continue
            for cid in result["connection_ids"]:
                platform = net_of.get(cid) or ""
                value = (sim.get(cid) or {}).get(key)
                if value in (None, [], "") or value == specs.default(platform, key):
                    continue
                unmet = self._unmet(entry, sim, cid, platform, key)
                if unmet:
                    failed.add(id(line))
                    self._refuse(op, entry, "requires_unmet", connection_ids=[cid],
                                 params={"key": key, "network": platform, "requires": unmet})
                    break
        return failed

    def _unmet(self, entry: Mapping, sim: dict, cid: str, platform: str, key: str) -> Optional[str]:
        need = (specs.field_specs(platform).get(key) or {}).get(specs.REQUIRES) or []
        stored = sim.get(cid) or {}
        for item in need:
            if item in _POST_GATES:
                gate = self._post_gate(entry, sim, cid)
                if gate:
                    return gate
                continue
            if item == VIDEO:
                kinds = self._part_one_kinds(entry)
                if kinds and "video" not in kinds:
                    return item
                continue  # a video, or no media yet: the post's own checks ask for it
            field, _, wanted = item.partition("=")
            if field == "post_type" and not stored.get(field):
                if (have := self._media_type(entry, platform)) is None:
                    continue  # no media yet: the post's own checks ask for it
            else:
                have = stored[field] if field in stored else self._starts_at(cid, platform, field)
            if wanted and str(have) not in wanted.split("|"):
                return item
            if not wanted and have in (None, "", []):
                return item
        return None

    def _part_one_kinds(self, entry: Mapping) -> set[str]:
        """The kinds of media part 1 of the post holds (``video``, ``image``…)."""
        from app.services.publish_media_preflight import media_by_part, sendable_and_expired_media
        from app.services.sessions.card_issues import card_post

        post = card_post(self.db, self.user, self.state, entry)
        return {m.media_type for m in media_by_part(post, sendable_and_expired_media(self.db, post)[0])[0]}

    def _media_type(self, entry: Mapping, platform: str) -> Optional[str]:
        """The kind of post its media makes on ``platform`` while the user picked none."""
        from app.services.publish_media_preflight import media_by_part, sendable_and_expired_media
        from app.services.sessions.card_issues import card_post

        post = card_post(self.db, self.user, self.state, entry)
        first = media_by_part(post, sendable_and_expired_media(self.db, post)[0])[0]
        return specs.provider(platform).effective_post_type(None, len(first), first[0].media_type) if first else None

    def _post_gate(self, entry: Mapping, sim: dict, cid: str) -> Optional[str]:
        """The network's own gates over the whole post (a ghost post: one part, no media): a settings or media
        issue the change brings that the post did not have (``card_issues.account_issues``)."""
        import uuid as uuid_mod

        from app.models.social_connection import SocialConnection
        from app.services.sessions.card_issues import account_issues, card_post

        conn = self.db.get(SocialConnection, uuid_mod.UUID(cid))
        if conn is None:
            return None
        changed = {**entry, "per_connection_settings": sim}

        def codes(card: Mapping) -> set[str]:
            return {i["code"] for i in account_issues(self.db, self.user, card_post(self.db, self.user, self.state,
                                                                                   card), conn)
                    if i.get("kind") in ("settings", "media")}

        new = codes(changed) - codes(entry)
        return sorted(new)[0] if new else None

    # -- the write -------------------------------------------------------------------------------
    def _write(self, op, entry: dict, current: list[str], updates: dict, added: list[str]):
        """One all-or-nothing card change: the accounts added, then every account's settings (``_apply``)."""
        from pydantic import ValidationError

        from app.schemas.session import UpdateSessionPostRequest

        fields: dict[str, Any] = {"connection_platform_settings": updates}
        main = str(entry.get("social_connection_id") or "")
        for key in _LEGACY_KEYS:
            if main in updates and key in updates[main]:
                fields[key] = updates[main][key]
        if added:
            if self._sent(entry, added):
                self._refuse(op, entry, "account_sent", connection_ids=self._sent(entry, added))
                return None
            from app.agents.graph.pipeline.schedule_setup_ops import MAX_ACCOUNTS

            if len(current) + len(added) > MAX_ACCOUNTS:
                self._refuse(op, entry, "too_many_accounts", params={"max": MAX_ACCOUNTS,
                                                                      "count": len(current) + len(added)})
                return None
            fields["target_connection_ids"] = current + added
        try:
            request = UpdateSessionPostRequest(**fields)
        except ValidationError as exc:
            logger.warning("[GRAPH:settings] request refused: %s", exc.errors())
            self._refuse(op, entry, "settings_invalid", connection_ids=list(updates),
                         params={"fields": {"errors": [{"field": ".".join(str(p) for p in e["loc"]),
                                                        "code": e["type"]} for e in exc.errors()]}})
            return None
        done = self._apply(op, entry, request, list(updates))
        if done is not None and added:
            self._done("set_accounts", "accounts_set", session_post_id=str(entry.get("id")),
                       connection_ids=current + added,
                       params={"mode": "add", "added": added, "removed": [], "cancelled": []})
        return done


# -- the reply's lines (English only for now) --------------------------------------
#: A video cover's refusals (``settings_cover.resolve``): ``{network}``, ``{types}`` and ``{mb}`` are
#: its network's rule (``cover_file.cover_words``).
COVER_LINES = {
    "cover_needs_file": "Which photo should be the {network} cover? Name a photo in this chat or a file in your media "
                        "library, or pick it under Cover in the post's {network} settings.",
    "cover_no_photo": "There is no photo {photo} in this chat to use as the cover (deleted, expired or never sent).",
    "cover_unsupported_type": "A {network} cover must be a {types} image — that one isn't, so I left the cover as "
                              "it was.",
    "cover_unavailable": "That file isn't in your media library, so I left the cover as it was.",
    "cover_too_large": "A {network} cover takes up to {mb} MB — that file is bigger, so I left the cover as it was.",
    "cover_library_full": "Your media library is full, so I couldn't keep that photo as the cover — free some space "
                          "and ask me again.",
    "cover_not_saved": "I couldn't save that photo as the cover just now — ask me again in a moment.",
}


def settings_line(state: Any, r: dict, uk: bool) -> Optional[str]:
    """The reply's line for a set_settings result, or a later op it skipped; None for any other."""
    from app.agents.graph.pipeline.schedule_card_ops import _label
    from app.agents.graph.pipeline.schedule_setup_ops import SKIPPED
    from app.agents.graph.schedule_finalize import _nets
    from app.agents.shared.networks import network_name

    code, params, n = r.get("code"), r.get("params") or {}, r.get("board_n")
    post = f"Post {n}" if n else "That post"
    lower = f"post {n}" if n else "that post"
    if code == SKIPPED and params.get("op") == "set_settings":
        return f"I didn't change {lower}'s settings: the change to it above didn't go through."
    if r.get("op") != "set_settings":
        return None
    ids = [str(c) for c in r.get("connection_ids") or []]

    def account_of(cid: Any) -> Optional[dict]:
        from app.agents.shared.connected_accounts import connected_accounts

        return next((a for a in connected_accounts(state) if str(a.get("id")) == str(cid)), None)

    def who(cid: Any) -> str:
        """"YouTube @me" — a preview network's account too (``network_name`` is copy, not access)."""
        account = account_of(cid)
        if account is None:
            return _label(state, cid) or _nets(state, [cid]) or "that account"
        from app.agents.shared.networks import account_handle

        name = network_name(account.get("platform"))
        handle = account_handle(account.get("platform"), account.get("username"))
        return f"{name} {handle}" if handle else name

    key, platform = str(params.get("key") or ""), str(params.get("network") or "")
    name = specs.label(platform, key) if key else "that setting"
    net = network_name(platform) if platform else "that network"
    whom = ", ".join(who(c) for c in ids) or net
    shown = specs.card_label(platform, key) if key else "That setting"
    def value(cid: Any) -> str:
        """The stored value in the card's words: a Pinterest board or a Discord channel by its name, never
        its id; a cover by the file it is."""
        if params.get("cover"):
            return str(params["cover"])
        if key == specs.choice_key(platform):
            choices = (state.get(specs.ACCOUNT_CHOICES_KEY) or {}).get(str(cid)) or []
            named = next((c.get("label") for c in choices if str(c.get("value")) == str(params.get("value"))), None)
            if named:
                from app.agents.graph.reply_language import quoted

                return quoted(named)  # its own name, never translated with the line
        return specs.value_label(platform, key, params.get("value"))

    def cut(cid: Any) -> str:
        """Their title the agent cut to the account's network limit (chat v2's ``shortened``)."""
        from app.agents.graph.pipeline.network_titles import title_rule

        rule = title_rule((account_of(cid) or {}).get("platform") or platform) if params.get("shortened") else None
        if rule is None or rule.field != key or not rule.max_chars:
            return ""
        return f" (shortened to fit {network_name(rule.platform)}'s {rule.max_chars}-character limit)"

    if code == "setting_set":  # the stored value in the card's words, never the user's
        made = " (written by me)" if params.get("generated") else ""
        moved = {True: " I took it off the post's media, so your other networks won't get it.",
                 False: " It's still in the post's media too — remove it there, or your other networks get it."
                 }.get(params.get("moved"), "")
        bare = specs.captionless(platform).get(str(params.get("value"))) if key == "post_type" else None
        no_caption = f" A {bare} shows no caption: only the photo or video goes out there, not the post's text." if bare else ""
        return "\n\n".join(f"{post} — {shown} on {who(c)}: {value(c)}{made}{cut(c)}." for c in ids) + moved + no_caption
    if code == "setting_unchanged":
        return f"{post} — {shown} on {whom} is already {value(ids[0] if ids else '')}{cut(ids[0] if ids else '')}."
    if code == "unknown_setting":
        keys = [specs.label(platform, k) for k in specs.field_specs(platform)] if platform else []
        if not platform:
            return f"None of your networks has a setting called {key.replace('_', ' ')!r}."
        return (f"{net} has no {key.replace('_', ' ')} setting — its settings are {', '.join(keys)}." if keys
                else f"{net} posts take no network settings.")
    if code == "settings_invalid":
        return f"{whom} doesn't take that {name} — it takes {specs.allowed_text(platform, key, labels=True)}."
    if code == "needs_value":
        if params.get("declaration"):
            return f"Only you can choose the {name} for {whom}: tell me which — {specs.allowed_text(platform, key, labels=True)}."
        return f"What should the {name} on {whom} be? It takes {specs.allowed_text(platform, key, labels=True)}."
    if code == "needs_community_link":
        return ("Send me the community's link (x.com/i/communities/…) or its id — I can't look X communities up "
                "by name.")
    if code == "requires_unmet":
        need = str(params.get("requires") or "")
        if need in ("ghost_multipart", "single_part"):
            return f"{post} can't be a ghost post on {whom}: a ghost post is a single post, and this one is a thread."
        if need in ("ghost_text_only", "no_media"):
            return f"{post} can't be a ghost post on {whom}: a ghost post has no media — take its media off first."
        if need == VIDEO:
            return f"The {name} on {whom} is a video's — {post} has no video."
        field, _, wanted = need.partition("=")
        if wanted:
            return (f"The {name} on {whom} applies only when its {specs.label(platform, field)} is "
                    f"{wanted.replace('|', ' or ')} — set that first.")
        return f"The {name} on {whom} needs its {specs.label(platform, field)} set first."
    if code == "needs_account":
        from app.agents.graph.pipeline.destination_account import said_no_account

        handles = [h for h in params.get("handles") or [] if h]
        if handles and said_no_account(state):  # its note just asked which one: said once
            return f"Tell me the account and I'll set the {name} there too."
        if not handles:
            return f"You have no {net} account connected — connect one on the Channels page, then ask me again."
        listed = ", ".join(f"@{h}" for h in dict.fromkeys(handles))
        return f"You have {len(handles)} {net} accounts ({listed}) — say which one gets the {name}, or say both."
    if code == "not_generatable":
        return f"I can write titles, tags and topics — tell me the {name} you want for {whom}."
    if code == "not_generated":
        return f"I couldn't write the {name} just now — tell me one, or ask me again."
    if code == "unknown_choice":
        listed = ", ".join(params.get("choices") or [])
        return f"That isn't one of {whom}'s {name}s — " + (f"its {name}s are {listed}." if listed else "it has none.")
    if code == "choices_unread":
        return (f"I couldn't read {whom}'s {name}s just now — reconnect it on the Channels page or pick the {name} "
                "on the card.")
    if code == "settings_unnamed":
        return f"Which setting should I change on {lower}?"
    if code == "unknown_account":
        return "That account isn't one you have connected — connect it on the Channels page."
    if code == "account_sent":
        return f"{post} already went out or is going out on {whom}, so I can't add it there — nothing changed."
    if code == "too_many_accounts":
        return f"A post can go to at most {params.get('max')} accounts — I left {lower} as it was."
    if code == "multipart_unsupported":
        return f"{post} is a thread, and {whom} doesn't take threads, so I left it as it was."
    if code == "publishing":
        return f"{post} is publishing right now, so I left it as it was — ask me again in a minute."
    if code == "staged_edit":
        return f"{post} has a text change still being saved — ask me again in a moment."
    if code == "card_changed":
        return f"{post} changed in the Calendar just now, so I left it as it was — ask me again."
    if code == "drafts_only":
        return f"An AI app started this chat, so I can't change {lower}'s queued delivery here."
    if code == "undeliverable":
        return f"{post}'s queued delivery couldn't take that change, so I left it as it was."
    if code in ("unknown_post", "post_not_found"):
        return "I couldn't find that post on the board — tell me its number."
    if code in COVER_LINES:
        from app.services.networks.cover_file import cover_words
        from app.services.networks.registry import PROVIDERS

        rule = cover_words(params["network"] if params.get("network") in PROVIDERS else "youtube")
        if code == "cover_unsupported_type" and str(params.get("mime") or "").startswith("video/"):
            return "That's a video — a {network} cover must be a {types} image, so I left the cover as it was.".format(**rule)
        return COVER_LINES[code].format(photo=params.get("photo") or "", **rule)
    return f"I couldn't save that change to {lower}'s settings, so nothing changed — try again."


__all__ = ["MAX_CHANGES", "SETTINGS_OPS", "SettingsOps", "community_id_from", "settings_line"]
