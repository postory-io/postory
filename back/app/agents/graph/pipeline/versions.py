"""Per-network versions of a Studio post ("Versions").

A chat with several accounts (``services/sessions/accounts.py``) gets ONE post with
a version per network: after the main account's post is written
(``post_runs.run_one_post``), each distinct *network profile* among the other
accounts — platform plus its registry text limit, so two free X accounts share
one — gets one adaptation on the user's writer model, in parallel: the shared
text, that network's registry rules and that account's style examples.

Length is checked with ``post_length``. Over the limit: one retry, then the
attempt is split into a thread by code (a network that threads) or the account
keeps the shared text and the turn says so.

A network that takes no multi-part posts (its registry ``thread_mode`` ``none``:
LinkedIn, YouTube, TikTok — ``post_variants.takes_parts``, the one rule the server and
the composer read) gets no version of a shared thread: without one it goes out with
part 1 alone (``post_variants.effective_post_parts``), nothing written or charged, and
the turn says so once per chat (:data:`THREAD_NOTE_SAID_KEY`); "make it one post for
LinkedIn" is an edit of that network's version (``network_edit``). The thread's parts
are never joined into one stored post while the composer shows the thread. A single shared post is adapted for it as for any network
(the writer's parts joined, it never keeps several). When the main account takes no
threads and another one does, a thread the user asked for
(``NormalizedPlan.version_thread``) is that account's version.

Each version lands as ``per_connection_settings[id] = {"target": True,
"parts_override": [...]}`` (``retarget_settings`` + ``merge_parts_overrides``): a
version equal to the shared text is not stored — and an older one is cleared, so an
account that now takes the shared text never keeps a version from before an edit —
and the main account's text is the shared text. ``save_session_post`` turns the targets into the draft's accounts,
so the composer opens with every account selected.

Billing: each stored adapted version adds one to the turn's
``NETWORK_VERSIONS_KEY`` (``CREDIT_COST_NETWORK_VERSION`` each, plan decision 3).
The user's own words kept word for word are never reworded: those versions are
split by code only, and free — kept as one post where they asked for a single one.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable, Mapping, Optional

from app.agents.graph.pipeline.carousel import CAPTION_HASHTAGS, takes_hashtags
from app.agents.graph.pipeline.held_text import mark_said, over_line
from app.agents.graph.pipeline.network_titles import (
    TITLE_KEY,
    apply_titles,
    rules_for,
    title_accounts,
    title_brief_section,
    title_copy,
)
from app.agents.graph.pipeline.post_accounts import chat_accounts
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.version_base import neutral_base
from app.agents.graph.pipeline.version_piece import edit_version
from app.agents.graph.pipeline.writers import run_writer_attempt
from app.agents.shared.networks import join_parts, network_name
from app.agents.shared.turn_skills import writer_skills_apply
from app.services import turn_credits
from app.services.networks.registry import PROVIDERS
from app.services.post_formats import PostFormatCard, resolve_format
from app.services.post_length import counting_note, post_length
from app.services.post_variants import merge_parts_overrides, retarget_settings
from app.services.sessions.accounts import NETWORK_VERSIONS_KEY
from app.services.sessions.part_split import split_to_fit

logger = logging.getLogger(__name__)

#: One try and one retry per network profile.
MAX_VERSION_ATTEMPTS = 2

@dataclass(frozen=True)
class Profile:
    """What a version is written to: the network and its per-part text limit."""

    platform: str
    limit: int


@dataclass
class Target:
    """One adaptation: a profile and the accounts that share it (the first one's style)."""

    profile: Profile
    account_ids: list[str]
    handle: Optional[str]
    context: Mapping[str, Any]
    thread_ok: bool
    base_parts: list[str]
    #: The user asked for a thread the main account cannot take: this version is
    #: one (``thread_ok`` targets only), of ``thread_parts`` parts when they named it.
    thread_wanted: bool = False
    thread_parts: Optional[int] = None
    #: An edit that shortened the post: no part of this version longer than it was
    #: (``build_versions(caps=…)``), under the network's limit.
    cap: Optional[int] = None
    #: The post format the shared post is written in, and the characters it holds a version to.
    card: Optional[PostFormatCard] = None
    format_limit: Optional[int] = None
    #: The shared post is this turn's finished edit: the version follows its shape (:func:`_follows_edit`).
    edited: bool = False
    #: A carousel caption: one caption, never a thread; hashtags where the network uses them.
    carousel: bool = False
    #: How these accounts showed the post's text word for word before a one-piece edit ("shared", "whole", "split":
    #: ``edit_versions.followers``): the version is code's, never a writer's. "": adapted as any other.
    follow: str = ""
    #: The adapted version these accounts hold, which the writer changes after a one-piece edit instead of adapting
    #: the post again (``version_piece``).
    stored: Optional[list[str]] = None
    #: The title and tags its writer returned (``network_titles.title_copy``), for a network
    #: whose post carries a title.
    title: Optional[dict] = None


@dataclass
class VersionsOutcome:
    settings: dict[str, Any]
    charged: int = 0
    notes: list[str] = field(default_factory=list)
    #: Accounts told their text is kept as written past their limit (``held_text``).
    held: list[str] = field(default_factory=list)
    #: Networks told "only part 1 goes out" this time: said once per chat (:data:`THREAD_NOTE_SAID_KEY`).
    thread_note_said: list[str] = field(default_factory=list)


#: The networks this chat was already told take only part 1 of a thread: said once per chat. A new key
#: (was ``_thread_note_said``, the "its version is one post"): a chat told that hears the new rule once.
THREAD_NOTE_SAID_KEY = "_part_one_note_said"
#: A run's result: the post's second part is only the link code put there (``link_reply.place_link_reply``).
LINK_PART_KEY = "link_part"


def remember_thread_notes(state: Any, outcome: VersionsOutcome) -> None:
    if outcome.thread_note_said:
        said = list(state.get(THREAD_NOTE_SAID_KEY) or [])
        state[THREAD_NOTE_SAID_KEY] = list(dict.fromkeys([*said, *outcome.thread_note_said]))


#: ``write(brief, run_id, target)`` → the writer's output, or None when unusable.
Writer = Callable[[str, str, Target], Awaitable[Optional[WriterOutput]]]
#: ``style(account_id, context, query)`` → that account's style examples block, or "".
Style = Callable[[str, Mapping[str, Any], str], Awaitable[str]]
#: ``(account id, context) -> the instructions block`` for that account's version.
Instructions = Callable[[str, Mapping[str, Any]], str]


def _label(platform: str) -> str:
    """The network's name in a sentence ("LinkedIn"), from the registry."""
    return network_name(platform)


def account_profile(platform: Optional[str], context: Optional[Mapping[str, Any]]) -> Optional[Profile]:
    """The account's profile, or None for a platform the registry has no rules for."""
    provider = PROVIDERS.get(platform or "")
    if provider is None:
        return None
    context = context or {}
    limit = context.get("text_limit") or provider.text.advise_limit(context)
    return Profile(provider.platform, int(limit))


def account_threads(platform: Optional[str], context: Optional[Mapping[str, Any]] = None) -> bool:
    """Whether the account takes a post of several parts: its network's ``thread_mode`` (a reply
    chain or comments), ``post_variants.takes_parts`` — the rule delivery and the composer read, so
    the chat never writes a version the server sends otherwise. An account whose part
    delivery needs a reconnect (its ``thread_state``) still takes them: its gate says so."""
    from app.services.post_variants import takes_parts

    return takes_parts(platform)


def part_one_line(platforms: Iterable[str]) -> str:
    """The turn's one line for networks that take only part 1 of a thread. English;
    finalize localizes every note."""
    names = [_label(p) for p in dict.fromkeys(platforms)]
    if not names:
        return ""
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    verb = "takes" if len(names) == 1 else "take"
    return (f"{listed} {verb} no multi-part posts, so only part 1 goes out there — ask for one post there "
            "to get the whole thread as one post.")


def _parts_of(out: Optional[WriterOutput]) -> list[str]:
    if out is None:
        return []
    parts = [p.strip() for p in (out.parts or []) if p and p.strip()]
    if len(parts) > 1:
        return parts
    text = (parts[0] if parts else (out.text or "")).strip()
    return [text] if text else []


def _over(parts: list[str], profile: Profile, limit: Optional[int] = None) -> list[tuple[int, int]]:
    """(part number, length) of each part past the profile's limit (or ``limit``)."""
    lengths = [post_length(profile.platform, part) for part in parts]
    return [(n, length) for n, length in enumerate(lengths, 1) if length > (limit or profile.limit)]


def _capped(target: Target) -> Optional[int]:
    """The target's cap when it is under the network's limit."""
    return target.cap if target.cap is not None and target.cap < target.profile.limit else None


#: A shared post under this many characters is a short ask: a network that reads fuller
#: (``writing_notes``: LinkedIn) keeps it short ("a short post about tea", 103
#: characters on X, came back as ~1,300 on LinkedIn, one line said three times).
SHORT_BASE = 400


def _short_cap(target: Target) -> Optional[int]:
    """The most a version of a short single post may run on a network that reads fuller:
    half again its length, at least 150 more — never the network's 600-1,300 range."""
    provider = PROVIDERS.get(target.profile.platform)
    if not provider or not provider.writing_notes or len(target.base_parts) != 1:
        return None
    base = _total(target.base_parts, target.profile)
    if not base or base >= SHORT_BASE:
        return None
    return min(target.profile.limit, max(round(base * 1.5), base + 150))


def _length_cap(target: Target) -> Optional[int]:
    """The cap a version is checked against below the network's limit, if any: the post format's is never
    passed, and a short post's own stays under it."""
    caps = [cap for cap in (_capped(target) or _short_cap(target), target.format_limit) if cap]
    return min(caps) if caps else None


def _follows_edit(target: Target) -> bool:
    """A refresh of a one-post format's version after an edit: the shared text holds the edit, its shape too. The
    edit's words applied again broke it: "Make it punchier" split LinkedIn's one sentence in two, and the format's
    own rule undid "Split it into two sentences"."""
    return target.edited and target.card is not None and target.card.max_chars is not None


def format_rules(target: Target) -> list[str]:
    """The post format's rules for a version: its length, its shape, a list kept a list. After an edit the shape is
    the edited text's: the format's where that text still keeps it, else the one the user asked for."""
    card, rules = target.card, []
    if card is None:
        return rules
    if card.max_chars is not None:
        limit = f"At most {target.format_limit} characters on every network. " if target.format_limit else ""
        if _follows_edit(target):
            rules.append(f"- {limit}Keep the shape of the post above, sentence for sentence: exactly as many "
                         "sentences and line breaks as it has, never one more or one fewer. One sentence there is one "
                         "sentence here, two there are two here.")
        else:
            rules.append(f"- The post is a {card.name} and this version stays one. {limit}{card.instruction}")
    if card.list_style:
        rules.append(f"- The post is a {card.name}: where it is a list, this version stays a list, every item on "
                     f"its own line and opening with its marker ({card.list_style}).")
    return rules


def request_section(request: str, label: str, source: str, applied: bool = False) -> list[str]:
    """What the creator asked of this post this turn, for a version to keep: a fixed
    opening the shared post kept was dropped from the Facebook version, whose brief had only
    the post. The model reads the request; what it asked of the whole turn or
    the source network — the post count, angles, length, shape — is not the version's. The
    writer's ``shortfall`` is not read here: asked for it, the adapter filled it with noise
    on 2 of 2 versions in a local walk ("…can't be two separate posts"). ``applied``: the post above already
    holds it (:func:`_follows_edit`), so a version keeps what it put in and never makes the change again."""
    if not request.strip():
        return []
    if applied:
        return ["", "## What the creator asked for this post — already done in the post above",
                request.strip(),
                "Never do it again here. Keep what it put in the post's text (a fixed opening or ending, a word, a "
                f"link, a sign-off), even where the How above would change it, unless the {label} rules above make "
                "it impossible."]
    return ["", "## What the creator asked for this post — keep it in this version",
            request.strip(),
            f"It was written for the whole turn: keep every requirement it sets for the post's text — "
            f"a fixed opening or ending, a word, a link, a sign-off — even where the How above would "
            f"change it, unless the {label} rules above make it impossible. The number of posts, their "
            f"angles, the length, the shape and what it asks of {source} alone are not this version's: "
            f"the post above and the {label} rules decide those."]


def version_brief(target: Target, primary_platform: Optional[str], examples: str, instructions: str = "",
                  base_instructions: str = "", request: str = "", titles: bool = True,
                  language: Optional[str] = None, distinct: bool = False) -> str:
    """The adaptation brief: the shared post, the network's registry rules, what the creator
    asked for this post this turn (``request``), the account's style and the creator's
    instructions for that account (the global ones and its own: S1).
    ``titles`` False: no title or tags are asked — an edit stores none (``build_versions``).
    ``language``: the post's own (``post_language``), named outright — a Threads account whose posts and style
    examples are Ukrainian turned an English X post's version Ukrainian, one post in two languages.
    ``base_instructions``: those the shared post was written under, when they differ — that
    account's alone, so the version drops what they put in (X's "End every post with the word
    BANANA." stayed in the Threads, LinkedIn and Bluesky versions, g).
    ``distinct``: the creator asked for a different text on each network (``per_network``): asked only to
    adapt, the versions came back as the shared text in other line breaks, each billed."""
    profile = target.profile
    provider = PROVIDERS.get(profile.platform)
    label = _label(profile.platform)
    source = _label(primary_platform) if primary_platform else "another network"
    shape = "thread" if len(target.base_parts) > 1 else "single post"
    numbered = "\n\n".join(f"[Part {n}] {p}" for n, p in enumerate(target.base_parts, 1))
    if target.carousel:
        tags = f" It has {CAPTION_HASHTAGS}." if takes_hashtags(profile.platform) else ""
        shape_rule = ("- This is the caption of a carousel (its slides are images): one caption, never a thread, "
                      f"no slide numbers or \"1/N\" markers. Return `parts` null.{tags}")
    elif target.format_limit:
        shape_rule = "- One post only. Return `parts` null."
    elif not target.thread_ok:
        shape_rule = "- One post only: this account cannot post a thread. Return `parts` null."
    elif target.thread_wanted:
        # The user asked for a thread; the main account's network takes none.
        count = f"of {target.thread_parts} parts" if target.thread_parts else "of as many parts as it needs"
        shape_rule = (f"- Write it as a thread {count}: the user asked for a thread, and {source} "
                      "takes none. Return the parts in `parts`, each one reading well on its own.")
    else:
        # A thread stays a thread where the account takes parts (a Facebook version of a
        # 3-part thread came back one post, its comments lost).
        shape_rule = (f"- Keep the {shape}'s shape: one post stays one post; a thread stays a thread of "
                      "several parts in `parts` (their number may change only to fit the limit).")
    rules = [
        f"- Each part at most {profile.limit} characters, a maximum, never a target. "
        f"{counting_note(profile.platform)}",
        shape_rule,
        *format_rules(target),
    ]
    if language:
        rules.append(f"- Write it in {language}, the post's language — whatever language this account's style "
                     "examples, other posts or instructions are in.")
    if _capped(target):
        rules.append(f"- Each part at most {target.cap} characters: the creator made the post shorter, and "
                     f"this {label} version was {target.cap} before — never make it longer.")
    if provider and provider.text.max_links:
        rules.append(f"- At most {provider.text.max_links} links.")
    if target.card is not None and target.card.max_chars is not None:
        pass  # the format says how long and how full it reads: no network's fuller read
    elif _short_cap(target) and not _capped(target):
        rules.append(f"- At most {_short_cap(target)} characters: the post is short, so this version stays "
                     "short — a little fuller is fine, never padded, never a line said twice, nothing new.")
    elif provider and not _capped(target):
        rules += [f"- {note}" for note in provider.writing_notes]  # how posts read there (LinkedIn: fuller)
    handle = f" (@{target.handle})" if target.handle else ""
    lines = [
        f"Adapt this {shape}, written for {source}, for {label}{handle}.",
        "",
        "## The post",
        numbered,
        "",
        f"## {label} rules",
        *rules,
        "",
        "## How",
        "Keep its meaning, facts, links, language and the creator's style. Fit it to how people "
        f"post on {label} (the rules above): the length, line breaks, and hashtags, @mentions or "
        f"calls to action that only work on {source}. Never add facts.",
        *request_section(request, label, source, _follows_edit(target)),
    ]
    if distinct:
        lines += ["", f"The creator asked for a different text on each network: write this {label} one anew, its "
                  f"own opening, order and wording, never the {source} post's sentences again; the same facts."]
    if examples:
        lines += ["", "## The creator's style on this account", examples]
    if base_instructions and base_instructions.strip() != instructions.strip():
        lines += ["", f"## The {source} account's instructions — not this account's",
                  f"The post was written under these instructions for the {source} account. They are that "
                  "account's alone: take out of the post what they put in (a word, phrase, opening or ending "
                  f"they ask for), unless the instructions for this {label} account or what the creator "
                  "asked for this post ask for the same.",
                  base_instructions]
    if instructions:
        lines += ["", f"Follow the creator's instructions for this {label} account:", instructions]
    title_section = title_brief_section(rules_for([profile.platform])) if titles else ""
    if title_section:  # its post carries a title: asked here, stored on its accounts
        lines += ["", title_section]
    return "\n".join(lines)


def _over_feedback(over: list[tuple[int, int]], profile: Profile) -> str:
    worst = ", ".join(f"part {n} is {length}" for n, length in over)
    return (
        f"\n\n## PREVIOUS ATTEMPT REJECTED\nToo long for {_label(profile.platform)}: {worst} characters; "
        f"each part must be at most {profile.limit}. Shorten it."
    )


async def _adapt(target: Target, brief: str, write: Writer, run_id: str) -> tuple[Optional[list[str]], Optional[str], bool]:
    """(parts, note, adapted): the version for ``target``; None parts keep the shared text."""
    profile, label = target.profile, _label(target.profile.platform)
    feedback = ""
    last: list[str] = []
    fitting: Optional[list[str]] = None
    for attempt in range(1, MAX_VERSION_ATTEMPTS + 1):
        try:
            out = await write(brief + feedback, f"{run_id}-try{attempt}", target)
        except Exception:
            # Provider error strings never reach the chat: logged only.
            logger.exception("[GRAPH:versions] %s writer failed (attempt %d)", profile.platform, attempt)
            out = None
        if title_copy(out):
            target.title = title_copy(out)[TITLE_KEY]
        parts = _parts_of(out)
        if len(parts) > 1 and not target.thread_ok:
            # Several parts for a network with no threads: one more try, else they are
            # joined into one post.
            feedback = "\n\n## PREVIOUS ATTEMPT REJECTED\nOne post only: return `parts` null."
            last = [join_parts(parts)]
            continue
        if not parts:
            feedback = "\n\n## PREVIOUS ATTEMPT REJECTED\nReturn the adapted post as the JSON object."
            continue
        over = _over(parts, profile)
        if not over:
            long = _over(parts, profile, _length_cap(target))
            if not long:
                return parts, None, True
            # Fits the network but longer than before a shortening edit: one more try; the
            # shortest such attempt is kept over a split or the shared text.
            if fitting is None or _total(parts, profile) < _total(fitting, profile):
                fitting = parts
            feedback = (f"\n\n## PREVIOUS ATTEMPT REJECTED\nToo long: "
                        f"{', '.join(f'part {n} is {length}' for n, length in long)} characters; "
                        f"each part must be at most {_length_cap(target)}. Shorten it.")
            continue
        last, feedback = parts, _over_feedback(over, profile)
    if fitting is not None and _short_cap(target) and not _capped(target):
        return None, None, False  # still padded past a short post's cap: the shared text stands
    if fitting is not None and target.format_limit and _over(fitting, profile, target.format_limit) and not _over(
            target.base_parts, profile, target.format_limit):
        return None, None, False  # past the post format's limit: the shared text, which keeps it, stands
    if fitting is not None:
        return fitting, None, True
    if not target.thread_ok:
        if last and not _over(last, profile):
            return last, None, True  # the writer's parts, joined: they fit as one post
        return _one_post(target)
    if not last and not _over(target.base_parts, profile):
        return None, None, False  # nothing usable written; the shared text fits as it is
    base = last or target.base_parts
    split = split_to_fit(base, profile.limit, profile.platform)
    if split:
        note = f"The {label} version was split into a thread to fit {profile.limit} characters a post."
        return split, note, bool(last)
    if not _over(target.base_parts, profile):
        return None, None, False
    return None, (
        f"The {label} version could not fit {profile.limit} characters, so it keeps the shared text."
    ), False


def _total(parts: list[str], profile: Profile) -> int:
    return sum(post_length(profile.platform, part) for part in parts)


def _one_post(target: Target, own_words: bool = False) -> tuple[Optional[list[str]], Optional[str], bool]:
    """A network with no threads, nothing usable from the writer: the shared text by code.

    A single post that fits needs no version; one over the limit keeps the shared
    text, said. A shared thread gets no version here: it goes out with part 1
    (``build_versions``, was the parts joined). English; finalize
    localizes every note.
    """
    profile, label = target.profile, _label(target.profile.platform)
    if len(target.base_parts) > 1 or not _over(target.base_parts, profile):
        return None, None, False
    if own_words:
        return None, f"Your text is over {label}'s {profile.limit} characters, so that account keeps it as written.", False
    return None, (
        f"The {label} version could not fit {profile.limit} characters, so it keeps the shared text."
    ), False


def _held_whole(target: Target) -> bool:
    """One post of the user's own words, asked as one (``build_versions(single=True)``), is over this limit."""
    return len(target.base_parts) == 1 and bool(_over(target.base_parts, target.profile))


def _rewrites(target: Target, asked: bool, own_instructions: bool) -> bool:
    """Whether the writer writes this network its own text, not the shared one by code: asked for (per network, or
    a version written for it before), the account's own instructions, a thread wanted there that the shared text is
    not, or one post over the limit of a network with no threads (code can neither split nor keep it)."""
    if asked or own_instructions or target.thread_wanted:
        return True
    return not target.thread_ok and len(target.base_parts) == 1 and bool(_over(target.base_parts, target.profile))


def _code_version(target: Target, single: bool = False, own: bool = True) -> tuple[Optional[list[str]], Optional[str], bool]:
    """The shared text (the user's own words, or ``own`` False the post written for the main account): kept as it
    is, split by code only when over the limit — never where they asked for a ``single`` post; a network with
    no threads keeps the shared text (:func:`_one_post`)."""
    profile, label = target.profile, _label(target.profile.platform)
    if single and _held_whole(target):
        line = over_line(profile.platform, profile.limit, target.context, _total(target.base_parts, profile), extra=True)
        return None, line, False
    if not target.thread_ok:
        return _one_post(target, own_words=True)
    if not _over(target.base_parts, profile):
        return None, None, False
    split = split_to_fit(target.base_parts, profile.limit, profile.platform)
    if split:
        what = "Your text" if own else "The post"
        return split, f"{what} was split into a {label} thread to fit {profile.limit} characters a post.", False
    return None, f"Your text is over {label}'s {profile.limit} characters, so that account keeps it as written.", False


def plan_targets(
    accounts: list[tuple[str, Optional[str], Mapping[str, Any]]], base_parts: list[str],
    *, thread_wanted: bool = False, thread_parts: Optional[int] = None,
    carousel: bool = False, keep: Iterable[str] = (), follow: Optional[Mapping[str, str]] = None,
    stored: Optional[Mapping[str, list[str]]] = None,
) -> tuple[Optional[Profile], list[Target], list[str]]:
    """(main profile, one target per distinct other profile, every extra account id).

    ``thread_wanted``: the user asked for a thread the main account cannot take; each
    target that threads writes one (``thread_parts`` parts when named). ``keep``: accounts
    whose own version stays as it is — no target is written for them. ``follow``:
    ``Target.follow`` per account; accounts of one profile that differ in it are targets apart, as those that
    differ in their ``stored`` version (``Target.stored``).
    """
    primary_profile = account_profile(accounts[0][1], accounts[0][2])
    targets: dict[tuple[Profile, str, tuple[str, ...]], Target] = {}
    extra_ids: list[str] = []
    kept = {str(a) for a in keep}
    for account_id, platform, context in accounts[1:]:
        extra_ids.append(account_id)
        if str(account_id) in kept:
            continue
        profile = account_profile(platform, context)
        if profile is None or (profile == primary_profile and (follow or {}).get(str(account_id)) != "split"):
            continue  # the shared text is already written to this profile
        key = (profile, (follow or {}).get(str(account_id), ""), tuple((stored or {}).get(str(account_id)) or ()))
        if key in targets:
            targets[key].account_ids.append(account_id)
            continue
        thread_ok = account_threads(profile.platform, context) and not carousel
        targets[key] = Target(
            profile, [account_id], context.get("username"), context, thread_ok, base_parts,
            thread_wanted=thread_wanted and thread_ok, thread_parts=thread_parts if thread_ok else None,
            carousel=carousel, follow=key[1], stored=list(key[2]) or None,
        )
    return primary_profile, list(targets.values()), extra_ids


def _part_one(targets: list[Target], base_parts: list[str], carousel: bool = False) -> list[Target]:
    """A shared thread on a network that takes one part: no version — it goes out with part 1."""
    return [t for t in targets if len(base_parts) > 1 and not carousel
            and not account_threads(t.profile.platform, t.context)]


def _base_parts(post: Mapping[str, Any]) -> list[str]:
    return [p for p in (post.get("parts") or []) if p and p.strip()] or [post.get("post") or ""]


async def build_versions(
    post: Mapping[str, Any],
    accounts: list[tuple[str, Optional[str], Mapping[str, Any]]],
    *,
    write: Writer,
    style: Optional[Style] = None,
    adapt: bool = True,
    run_id: str = "version",
    thread_wanted: bool = False,
    thread_parts: Optional[int] = None,
    instructions: Optional[Instructions] = None,
    base_instructions: str = "",
    request: str = "",
    account_only: Optional[Instructions] = None,
    caps: Optional[Mapping[str, int]] = None,
    shared_instructions: str = "",
    carousel: bool = False,
    thread_note_said: Iterable[str] = (),
    keep: Optional[Mapping[str, list[str]]] = None,
    titles: bool = True,
    card: Optional[PostFormatCard] = None,
    format_limit: Optional[int] = None,
    edited: bool = False,
    single: bool = False,
    follow: Optional[Mapping[str, str]] = None,
    made: Optional[Mapping[str, list[str]]] = None,
    stored: Optional[Mapping[str, list[str]]] = None,
    text_before: str = "",
    per_network: bool = False,
    rewrite_ids: Iterable[str] = (),
    join_ids: Iterable[str] = (),
) -> VersionsOutcome:
    """The post's ``per_connection_settings`` with a version per extra network profile.

    Every network takes the shared text by default, split or kept by code where its limit needs it
    (:func:`_code_version`, free); the writer rewrites it for a network only where :func:`_rewrites` holds —
    ``per_network`` (the user asked for a text per network), ``rewrite_ids`` (accounts whose version was written
    for them before this edit), that account's own instructions, a thread wanted there, or one post that cannot
    fit a network with no threads ("…").

    ``thread_wanted`` / ``thread_parts``: ``NormalizedPlan.version_thread`` and its
    part count — a thread the main account cannot take, written for each account
    that can. ``request``: what the creator asked for this post this turn
    (:func:`turn_request`), which every version keeps. ``base_instructions``: the
    main account's own instructions alone, compared with each account's own
    (``account_only``) — the general instructions and the skills hold for every account, so they are
    never taken out of a version; ``shared_instructions`` (those two) reach
    the neutral base, so a requirement both they and the main account impose stays in it
    and in a version that falls back to it. ``caps``: ``{account id: the
    longest part its version had}`` after an edit that shortened the post — a version no
    longer than it was (the request alone let "Make it shorter" grow Threads 190→194).
    ``keep``: ``{account id: its own version}`` that stays as it is, never re-adapted — one an
    edit of this turn set, or one the user made on the main account's network; its
    entry stays exactly as the post holds it (a one-text version is not turned into parts).
    ``titles``: a version's title and tags go on its accounts that hold none — False for an edit of
    an existing post, which sets no new setting. ``card`` / ``format_limit``: the post
    format the post is written in and its characters where they hold it (``NormalizedPlan.post_format``);
    a version of one post keeps both, under its network's own limit. ``edited``: ``post`` is this turn's
    finished edit, whose shape a one-post format's version follows (:func:`_follows_edit`). ``single``: the user's own words
    (``adapt`` False) asked as one post — kept as written on every account, never split.
    ``follow``: ``{account id: Target.follow}`` after a one-piece edit — its version is the text by code, free;
    the main account's "split" one too, the one case its own version is written here (``edit_versions.main_splits``).
    ``made``: ``{account id: its adapted version with that edit made by code}``, stored as it is, free; ``stored``: the
    adapted versions the writer makes it in, from the post's ``text_before`` (``version_piece``).
    ``join_ids``: accounts whose network takes one part that get the parts as one post by code, free, where it fits
    its limit: a post whose second part is only its link (:func:`add_network_versions`), which part 1 alone would
    lose there; over the limit, part 1 and its note as any thread.
    """
    base_parts = _base_parts(post)
    keep = {str(k): list(v) for k, v in (keep or {}).items() if v}
    from app.agents.tools.post_language import post_language

    language = post_language(post)  # every version in the post's own language
    primary_profile, targets, extra_ids = plan_targets(
        accounts, base_parts, thread_wanted=thread_wanted and adapt, thread_parts=thread_parts, carousel=carousel,
        keep=[*keep, *(made or {})], follow=follow, stored=stored)
    part_one = _part_one(targets, base_parts, carousel)
    targets = [t for t in targets if t not in part_one]
    joins, whole = {str(a) for a in join_ids}, join_parts(base_parts)
    joined = [t for t in part_one if joins.intersection(map(str, t.account_ids)) and not _over([whole], t.profile)]
    part_one = [t for t in part_one if t not in joined]
    for target in targets if card is not None and not carousel else []:
        if target.thread_wanted:
            continue
        target.card, target.edited = card, edited
        if format_limit and len(base_parts) == 1:
            target.format_limit = min(format_limit, target.profile.limit)
            target.thread_ok = False  # one post, never split
    for target in targets if caps else []:
        held = [caps[a] for a in target.account_ids if a in caps]
        target.cap = min(held) if held else None
    primary_platform = primary_profile.platform if primary_profile else accounts[0][1]
    own = {id(t): instructions(t.account_ids[0], t.context) if instructions else "" for t in targets}
    exclusive = account_only or instructions
    rewritten = {str(a) for a in rewrite_ids}

    def rewrites(t: Target) -> bool:
        mine = (exclusive(t.account_ids[0], t.context) if exclusive else "").strip()
        # The account's own instructions differ from the main account's: either one's are not for the other.
        return _rewrites(t, per_network or any(str(a) in rewritten for a in t.account_ids),
                         mine != base_instructions.strip())

    rewrite = {id(t) for t in targets if rewrites(t)}
    differ = [t for t in targets if id(t) in rewrite and not t.follow and not t.stored and base_instructions.strip()
              and (exclusive(t.account_ids[0], t.context) if exclusive else "").strip() != base_instructions.strip()]
    differ_ids = {id(t) for t in differ}
    if adapt and differ:  # adapted from the post without the main account's own instructions
        neutral = await neutral_base(write, differ[0], base_parts, _label(primary_platform) if primary_platform
                                     else "main", base_instructions, run_id, request=request,
                                     keep=shared_instructions)
        for target in differ if neutral != base_parts else []:
            target.base_parts = neutral

    async def one(index: int, target: Target):
        if target.follow:
            parts, note, adapted = _code_version(target, target.follow == "whole")
            # It was split before the edit: nothing new to say.
            return parts, None if parts and target.follow == "split" else note, adapted
        if not adapt:
            return _code_version(target, single)
        if id(target) not in rewrite:
            return _code_version(target, own=False)
        source_instructions = base_instructions if id(target) in differ_ids and target.base_parts is base_parts else ""
        if target.stored and (target.thread_ok or len(target.stored) == 1):
            parts, note, adapted = await edit_version(
                target, target.stored, text_before, base_parts[0], language, write,
                f"{run_id}-{target.profile.platform}{index}-piece", _parts_of)
            if parts:
                return parts, note, adapted
            source_instructions = base_instructions  # past the limit: adapted again, below
        examples = ""
        if style is not None:
            try:
                examples = await style(target.account_ids[0], target.context, " ".join(base_parts)[:200])
            except Exception:
                logger.exception("[GRAPH:versions] style examples failed for %s", target.profile.platform)
        brief = version_brief(target, primary_platform, examples, own[id(target)],
                              source_instructions, request, titles=titles, language=language, distinct=per_network)
        return await _adapt(target, brief, write, f"{run_id}-{target.profile.platform}{index}")

    results = await asyncio.gather(*[one(i, t) for i, t in enumerate(targets)])
    # Every extra account starts at the shared text: one whose version now equals it
    # (or falls back to it, or needs none) loses an older version, which would else
    # go out with the text from before an edit.
    overrides: dict[str, Optional[list[str]]] = {account_id: (made or {}).get(str(account_id))
                                                 for account_id in extra_ids if str(account_id) not in keep}
    main_id, main_platform, main_context = accounts[0]
    if primary_profile is not None and (follow or {}).get(str(main_id)) == "split":
        overrides[main_id] = _code_version(Target(primary_profile, [main_id], None, main_context or {},
                                                  account_threads(main_platform, main_context), base_parts))[0]
    overrides.update({account_id: [whole] for t in joined for account_id in t.account_ids})
    outcome = VersionsOutcome(settings={})
    canonical = [p.strip() for p in base_parts]
    said = set(thread_note_said)
    unsaid = [t.profile.platform for t in part_one if t.profile.platform not in said]
    if unsaid:  # once per chat, never again on every thread edit
        outcome.notes.append(part_one_line(unsaid))
        outcome.thread_note_said.extend(dict.fromkeys(unsaid))
    for target, (parts, note, adapted) in zip(targets, results):
        if not target.thread_ok and parts and len(parts) > 1:
            # The last guard: a version for a network with no threads is one post (a carousel's caption).
            logger.warning("[GRAPH:versions] %s version of %d parts joined into one post",
                           target.profile.platform, len(parts))
            parts = [join_parts(parts)]
        if note:
            outcome.notes.append(note)
        if target.thread_wanted and parts and len(parts) > 1:
            outcome.notes.append(f"The {_label(target.profile.platform)} version is a thread of {len(parts)} parts.")
        if not parts and target.base_parts is not base_parts:
            parts = target.base_parts  # no version written: the post without the main account's own words
        if not parts or parts == canonical:
            continue
        for account_id in target.account_ids:
            overrides[account_id] = parts
        outcome.charged += 1 if adapted else 0
    outcome.held = [a for t in targets if (t.follow == "whole" if t.follow else single and not adapt)
                    and _held_whole(t) for a in t.account_ids]
    settings = retarget_settings(post.get("per_connection_settings"), [accounts[0][0], *extra_ids])
    settings = merge_parts_overrides(settings, overrides, canonical_parts=base_parts)
    for target in targets if titles else []:  # a version's title and tags on its accounts without one
        # never replacing a title the post holds (the user may have typed it)
        settings = apply_titles(settings, [(a, target.profile.platform, None) for a in target.account_ids],
                                target.title, keep=True)
    outcome.settings = settings
    return outcome


def version_count(post: Mapping[str, Any], accounts: list[tuple[str, Optional[str], Mapping[str, Any]]],
                  keep: Optional[Mapping[str, list[str]]] = None, follow: Optional[Mapping[str, str]] = None,
                  stored: Optional[Mapping[str, list[str]]] = None, *, per_network: bool = False,
                  rewrite_ids: Iterable[str] = (), account_only: Optional[Instructions] = None,
                  base_instructions: str = "") -> int:
    """How many versions :func:`build_versions` may write for this post: what is reserved before its writers (``keep``:
    the ones code makes too) — only where the writer would write one (:func:`_rewrites`, same arguments)."""
    base_parts = _base_parts(post)
    targets = plan_targets(accounts, base_parts, keep=[str(k) for k, v in (keep or {}).items() if v],
                           follow=follow, stored=stored)[1]
    written = [t for t in targets if not t.follow]
    written = [t for t in written if t not in _part_one(written, base_parts)]
    rewritten = {str(a) for a in rewrite_ids}
    return len([t for t in written if _rewrites(
        t, per_network or any(str(a) in rewritten for a in t.account_ids),
        (account_only(t.account_ids[0], t.context) if account_only else "").strip() != base_instructions.strip())])


def expected_versions(state: Any, norm: Any) -> int:
    """How many network versions each new post of this turn may be written: what its price is
    reserved for. The user's own words are split by code, free."""
    from app.agents.graph.pipeline.destination_account import version_accounts

    if getattr(norm, "keep_wording", False) or norm.plan.sub_mode == "FORMAT":
        return 0
    accounts = version_accounts(state, chat_accounts(state))
    if len(accounts) < 2:
        return 0
    targets = plan_targets(accounts, [""])[1]
    if norm.is_thread:  # a network that takes one part gets no version of a thread
        targets = [t for t in targets if account_threads(t.profile.platform, t.context)]
    if not getattr(norm.plan, "per_network", False) and not getattr(norm, "version_thread", False):
        # The shared text goes everywhere by code: only an account with its own instructions, or a network with no
        # threads the post may not fit, can be written a version (``build_versions``).
        own, base = account_instructions(state, shared=False), base_account_instructions(state, shared=False).strip()
        targets = [t for t in targets if not account_threads(t.profile.platform, t.context)
                   or own(t.account_ids[0], t.context).strip() != base]
    return len(targets)


def turn_request(norm: Any) -> str:
    """What the creator asked for this post this turn, as the main writer read it
    (``briefs.build_brief``): a Recreate's own ask, else the planner's self-contained
    brief — never the raw message, which may be a pasted article or a bare "again"."""
    if getattr(norm, "recreate_source_text", None):
        return str(getattr(norm, "recreate_request", None) or "")
    plan = getattr(norm, "plan", None)
    return str(getattr(plan, "brief", "") or "")


def _model_writer(ctx: Any, slug: str) -> Writer:
    from app.services.sessions.stub_turn import _canned_writer, stub_writer_output

    if stub_writer_output(ctx.state) is not None:
        return _canned_writer  # a dev stub's turn: the canned per-network writer (stub_turn.py)

    async def write(brief: str, run_id: str, target: Target) -> Optional[WriterOutput]:
        return await run_writer_attempt(ctx, slug, brief, run_id, brief_only=True)
    return write


def account_instructions(state: Any, *, skills: bool = True, shared: bool = True) -> Instructions:
    """Each version's instructions: those of the account it is for (the global ones and
    its own), never the chat's main account's. ``skills``: as the shared post
    took this turn's (``turn_skills.writer_skills_apply``); ``shared`` False: the
    account's own alone, without the general instructions and the skills."""
    from app.agents.shared.preference_helpers import build_writer_preferences_display
    from app.agents.tools.post_limits import account_view

    def read(account_id: str, context: Mapping[str, Any]) -> str:
        return build_writer_preferences_display(account_view(
            state, account_id, context.get("platform"), context.get("username"), context),
            skills=skills, shared=shared, notes=False)  # the notes: writers.WRITER_CORE
    return read


def shared_writer_instructions(state: Any, *, skills: bool = True) -> str:
    """What holds for every account: the general writer instructions and, with ``skills``,
    this turn's skills — the part of ``account_instructions`` a version never takes out (R2-04)."""
    from app.agents.shared.preference_helpers import general_writer_block
    from app.agents.shared.turn_skills import writer_skills_section

    return "\n\n".join(p for p in (general_writer_block(state),
                                    writer_skills_section(state) if skills else "") if p)


def base_account_instructions(state: Any, *, skills: bool = True, shared: bool = True) -> str:
    """The instructions the shared post was written under: the account it is written
    for (``post_limits.writing_state``: the named network's, else the chat's main one) —
    the block ``briefs.build_brief`` gives every post, the faithful one too."""
    from app.agents.shared.preference_helpers import build_writer_preferences_display
    from app.agents.tools.post_limits import writing_state

    return build_writer_preferences_display(writing_state(state), skills=skills, shared=shared, notes=False)


async def _account_style(account_id: str, context: Mapping[str, Any], query: str) -> str:
    """That account's own style profile, resolved into its context like the main account's."""
    from app.agents.tools.voice_tools import voice_profile_block

    return voice_profile_block(context)


async def add_network_versions(
    ctx: Any, slug: str, norm: Any, result: dict[str, Any], *, write: Optional[Writer] = None,
    style: Optional[Style] = _account_style, title: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """``run_one_post``'s hook: the new post's versions for the chat's other networks.

    Updates the staged ``_pending_post`` in place (re-assigned, so the state delta
    carries it) and returns ``result`` with a ``versions_note`` when one is owed.
    ``title``: the writer's title and tags (``network_titles.title_copy``), stored on
    each account whose network's post carries a title — the only account's too.
    """
    from app.agents.graph.pipeline.destination_account import own_state, version_accounts
    from app.services.studio_drafts import ACCOUNTS_SET_KEY

    link_part = bool(result.get(LINK_PART_KEY))
    result = {k: v for k, v in result.items() if k != LINK_PART_KEY}
    post_id = result.get("post_id") if result.get("success") else None
    state = ctx.state
    key = f"_pending_post:{post_id}"
    post = state.get(key) if post_id else None
    # A network the user named limits them to its accounts (destination_account); a post redone beside
    # others on other accounts, to its own (``keep_own_accounts``): ``own`` is read, ``state`` is written.
    own = own_state(state, (post or {}).get("planned_ordinal"))
    accounts = version_accounts(own, chat_accounts(state)) if post else []
    if post:
        # The accounts this create put the post on are its own: a later edit keeps them and never
        # adds the chat's others back ("only X", or one the user unticks after), and a later
        # "Write for" never moves it — its main account written out, none at all ``accounts_cleared``.
        from app.services.sessions.account_set import stamp

        post = state[key] = stamp(state, {**post, ACCOUNTS_SET_KEY: True})
    if len(accounts) < 2:
        titled = apply_titles(post.get("per_connection_settings"), title_accounts(own), title) if post else {}
        if titled != (post or {}).get("per_connection_settings", {}):
            state[key] = {**post, "per_connection_settings": titled}
        return result
    keeps = bool(getattr(norm, "keep_wording", False))
    own_words = bool(keeps or result.get("own_text"))
    # A formatted text (FORMAT) keeps its split, a carousel its caption: only words kept exactly are one post everywhere,
    # and only where the user asked for one (exact text alone is split on an account it is over).
    single = (keeps and bool(getattr(norm, "single_post", False)) and not getattr(norm, "slide_mode", "")
              and norm.plan.sub_mode != "FORMAT")
    skills = writer_skills_apply(norm)
    outcome = await build_versions(
        post, accounts, write=write or _model_writer(ctx, slug), style=style,
        adapt=not own_words, single=single, run_id=f"post{post_id}-version",
        thread_wanted=bool(getattr(norm, "version_thread", False)),
        thread_parts=getattr(norm, "version_thread_parts", None),
        instructions=account_instructions(state, skills=skills),
        # Only what the main account's own instructions put in is taken out.
        base_instructions=base_account_instructions(own, shared=False),
        account_only=account_instructions(state, shared=False),
        shared_instructions=shared_writer_instructions(state, skills=skills),
        request=turn_request(norm),
        thread_note_said=state.get(THREAD_NOTE_SAID_KEY) or (),
        carousel=bool(getattr(norm, "slide_mode", "")),
        card=resolve_format(getattr(norm, "post_format", "")),
        format_limit=getattr(norm, "format_limit", None),
        per_network=bool(getattr(getattr(norm, "plan", None), "per_network", False)),
        join_ids=[a[0] for a in accounts[1:]] if link_part else (),
    )
    remember_thread_notes(state, outcome)
    mark_said(state, post_id, outcome.held)
    state[key] = {**post, "per_connection_settings": apply_titles(outcome.settings, accounts, title, keep=True)}
    if outcome.charged:
        state[NETWORK_VERSIONS_KEY] = int(state.get(NETWORK_VERSIONS_KEY) or 0) + outcome.charged
        turn_credits.add_versions(outcome.charged)
    logger.info(
        "[GRAPH:versions] post %s: %d account(s), %d version(s) charged, %d note(s)",
        post_id, len(accounts), outcome.charged, len(outcome.notes),
    )
    if not outcome.notes:
        return result
    return {**result, "versions_note": " ".join(outcome.notes)}
