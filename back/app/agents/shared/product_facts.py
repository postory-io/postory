"""What Postory actually is, for the agents that answer questions about it.

The consultant may assert only these facts about the product; without them it
answers capability questions from its priors and gets them wrong.

Every line here is checked against the codebase. Keep it that way: this block is
the ONLY thing the consultant is allowed to assert about the product, and the
instruction tells it to say "I'm not sure" rather than extend the list. Every
network fact is generated from the network registry (``services/networks``: its
providers' limits, media rules and capabilities, worded by ``capability_copy``),
so a new network needs only its registry entry.

The networks follow whom the turn acts for (``registry.acting_user``): a network in
preview (Google Business Profile) is a publishing
network for an admin or app reviewer and writing-only for everyone else. So the sheet
has two variants, never one per user (the prompt cache): ``POSTORY_PRODUCT_FACTS``
(no preview access, what a static prompt holds) and ``PREVIEW_PRODUCT_FACTS``;
``turn_product_facts`` picks the turn's, ``preview_facts_callback`` swaps it into an
agent's static prompt (a reviewer's chat was told Facebook Pages are
writing-only and refused their comments).
"""

from dataclasses import fields
from types import SimpleNamespace
from typing import Any, Optional

from app.agents.shared.networks import providers
from app.agents.shared.price_facts import chat_prices_line, image_price_facts, plans_lines
from app.config import settings
from app.edition_text import account_checker, sold
from app.services.networks.base import Capabilities, NetworkProvider
from app.services.networks.capability_copy import CAPABILITY_COPY, STATE_COPY
from app.services.networks.catalog import writing_only_limits
from app.services.networks.registry import acting_for, acting_user, preview_access

SUPPORT_EMAIL = settings.support_email
#: Who answers a person here: our inbox, or in a self-hosted copy that names none, whoever runs it.
_SUPPORT_IS = f"Support is email only: {SUPPORT_EMAIL}." if SUPPORT_EMAIL else "This copy names no support address."
_POINT_AT = f"point them at {SUPPORT_EMAIL}" if SUPPORT_EMAIL else "point them at whoever runs this copy of Postory"
_GIVE_THEM = f"give them {SUPPORT_EMAIL}" if SUPPORT_EMAIL else "send them to whoever runs this copy"
#: Where the cloud has a team to pass a question to; a self-hosted copy has none.
_PASS_IT_ON = sold(" and\n  offer to pass it to the team")


def _and(names: list[str]) -> str:
    """"X, Threads and Bluesky"."""
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)


def _or(words: list[str]) -> str:
    return " or ".join([", ".join(words[:-1]), words[-1]]) if len(words) > 1 else "".join(words)


def _with(capability: str, networks: list[NetworkProvider]) -> str:
    """The publishing networks where ``capability`` is available, "X, Threads and Bluesky"."""
    return _and([p.network_name for p in networks if p.capability_state(None, capability) == "available"])


def _account_name(provider: NetworkProvider) -> str:
    """"X (Twitter)": the network's name and its provider's first plain-word alias."""
    alias = next((a for a in provider.aliases if a.isalpha() and a != provider.platform), None)
    return f"{provider.network_name} ({alias.title()})" if alias else provider.network_name


def _network_line(provider: NetworkProvider, networks: list[NetworkProvider]) -> str:
    """One network's post length, media rule and what it can't do among the
    capabilities two other publishing networks or more can (``capability_copy``'s
    words, en): one network's own feature (X Communities, Threads ghost posts) is
    no gap of the rest."""
    name, text = provider.network_name, provider.text
    threads = provider.thread_mode == "thread" and provider.capability_state(None, "thread") == "available"
    length = f"{text.limit:,} characters" + (
        f" ({text.premium_limit:,} with {name} Premium)" if text.premium_limit else "")
    shape = f"a post or a thread, each part up to {length}" if threads else f"one post up to {length}"
    media = provider.media_rule_line().removeprefix(f"{name}: ").rstrip(".")
    line = f"- {name}: {shape}; {media}."
    from app.services.networks.registry import attachment_limits
    from app.services.networks.base import duration_label, size_label

    limits = attachment_limits(provider)
    line += (f" Each photo up to {size_label(limits['max_image_bytes'])}, each video up to "
             f"{size_label(limits['max_video_bytes'])}")
    if limits["max_video_seconds"]:
        line += f" and {duration_label(limits['max_video_seconds'])} long"
    if limits["max_gif_bytes"]:
        line += f", an animated GIF up to {size_label(limits['max_gif_bytes'])}"
    line += "."
    for kind in provider.post_types():
        sizes = [size_label(kind.max_video_bytes) if kind.max_video_bytes else "",
                 f"{duration_label(kind.max_video_seconds)} long" if kind.max_video_seconds else ""]
        if any(sizes):
            line += f" A {kind.label.lower()} video up to {' and '.join(x for x in sizes if x)}."
    elsewhere = {
        cap.name for cap in fields(Capabilities)
        if sum(other is not provider and other.capability_state(None, cap.name) == "available"
               for other in networks) >= 2
    }
    refused: dict[str, list[str]] = {}
    for cap in fields(Capabilities):
        state = provider.capability_state(None, cap.name)
        if cap.name in elsewhere and state != "available":
            refused.setdefault(state, []).append(cap.name)
    if refused.get("unsupported"):
        nouns = [CAPABILITY_COPY[c]["noun"]["en"] for c in refused.pop("unsupported")]
        line += " " + STATE_COPY["unsupported"]["en"].format(network=name, noun=_or(nouns)) + "."
    for state, names in refused.items():
        template = STATE_COPY.get(state, {}).get("en")
        if template:
            line += " " + "; ".join(
                template.format(network=name, label=CAPABILITY_COPY[c]["label"]["en"],
                                noun=CAPABILITY_COPY[c]["noun"]["en"]) for c in names) + "."
    return line


def network_facts() -> str:
    """The networks paragraph, from the registry, for whom the turn acts: every
    publishing network open to them (paused ones left out) in its order with its
    limits and what it can't do; what no network allows; the writing-only networks
    (the preview ones not open to them)."""
    networks = providers(publishing=True)
    lines = [f"Publishing and connected accounts: {_and([_account_name(p) for p in networks])}."]
    lines += [_network_line(p, networks) for p in networks]
    nowhere = [
        CAPABILITY_COPY[cap.name]["noun"]["en"] for cap in fields(Capabilities)
        if networks and all(p.capability_state(None, cap.name) != "available" for p in networks)
    ]
    if nowhere:
        lines.append(f"No network allows {_or(nowhere)}.")
    writing_only = [name.title() for name in writing_only_limits(acting_user())]
    if writing_only:
        lines.append(f"{_and(writing_only)} are writing destinations only, not connected publishing accounts.")
    return "\n".join(lines)


#: How a chat image is paid for, where this edition sells.
_IMAGE_CHARGE = sold("""; it is charged from credits, and
  with too few credits the posts are still written and the image card offers Buy
  credits""")
_CHECKER = account_checker()
#: Where account checks are done, when there is such a place to point to.
_CHECKS_AT = (
    f""": those tools are at {_CHECKER[0]} ({_CHECKER[1]}); point there
in one plain line and never offer them as a Postory feature"""
    if _CHECKER else "; never offer them as a Postory feature"
)


def build_product_facts() -> str:
    """The fact sheet: hand prose for what no registry field holds, every network
    fact read from the registry."""
    from app.agents.graph.pipeline.carousel import DRAW_MAX
    from app.plans import CREDIT_COST_POST_ASSISTANT

    networks = providers(publishing=True)
    archive = _with("archive", networks)
    replies = _with("replies", networks)
    part_delay = _with("part_delay", networks)
    thread_parts = _with("thread", networks)
    publishing = _and([p.network_name for p in networks])
    return f"""\
## What Postory is and does — the ONLY product facts you may state
Postory is a social media scheduler you run with AI, and it creates the content too. Two equal halves:
1. Run and schedule with AI: one calendar that publishes to every connected network, run from
   Postory's own agent (this chat), ChatGPT, Claude and other AI apps over MCP, automations
   (n8n, Make, Zapier) or the REST API.
2. Create with AI: posts, threads, images, carousels and short videos.
When asked what Postory is, answer with both halves in plain words first; add the details
below only as the question needs. AI Post Studio is the agent's writing and planning workspace.

{network_facts()}
LinkedIn is personal profiles only (no company pages). Facebook is Pages only (no personal profiles).
Instagram is professional accounts only (Business or Creator).
TikTok posts take their settings in the post itself, like every network: who can view it (the user picks it;
there is no default), comments, duet, stitch, a paid-content label, the AI label and the cover, or sending it to
their TikTok inbox to finish in the app. Who can view it and what is allowed start at the user's last choice.

It can:
- Write posts from an idea, notes, an article or YouTube link; edit, translate,
  regenerate and make multi-part threads. Every post card in the chat has
  Fix & Format (spelling, grammar and layout{sold(f", {CREDIT_COST_POST_ASSISTANT:g} credits")}); text the
  user already has goes in a message with the /fix-format skill (Fix & Format).
  There is no separate Formatter page. Settings → AI Instructions saves writing preferences; a
  message that names a skill uses it for that request.
- The Studio chat adds follow-up comments as thread parts on {thread_parts}, like the editor's
  "Add comment / post". Ask to add a comment with a delay, or change/clear an existing part's wait:
  1–120 minutes after the previous part on {part_delay}; the root post has no delay.
- Fit drafts to each channel from its saved posts ({archive}). Select several connected
  accounts before generating to get per-account versions; review them on the post's
  account tabs.
- Watch a video the user uploads, when asked for its caption or a post from it: what is said in it, the
  text on screen and what it shows; give its transcript in the chat. It burns no subtitles into a video.
- Attach uploaded images or video using Add media on a Studio card or in the editor.
  From library in the editor reuses uploaded media. Generate image beside upload
  controls creates AI images{sold(", with the price shown before generation")}; ALT adds image
  descriptions. The chat composer's image button (beside Format) holds the image
  settings: model{sold(" (with prices)")}, shape and where an image goes. The chat makes an image
  only when asked ("make an image of…", "write a post about X and create an image for
  it", "change the image on post 2", a photo attached with "make it warmer"), in the same
  reply, with those settings unless the words name others; up to 4 per message, a carousel
  ("make a 6-slide carousel about X") up to {DRAW_MAX} slides. Each
  lands in the chat as a numbered photo and on its post{_IMAGE_CHARGE}. AI video is made too (the video action; models{sold(", prices")} and how to plan a scene: the
  video-director skill).
{image_price_facts()}
- Save drafts, schedule, queue, move and cancel posts from chat. For example:
  "schedule the second post tomorrow at 9". "Publish it" in chat publishes at
  once; a post card's Publish now names its accounts and asks first. Scheduled posts publish without
  an open tab. Queue uses each selected account's next free weekly posting slot,
  configured on its account page, in the calendar timezone.
- Change a post from chat as its card's buttons do: which accounts it goes to ("only X and
  Threads"), each account's network settings ("turn on ghost for Threads", "only people I
  follow can reply on X", "add a YouTube title: …", an X community by its link), what holds
  it back ("what's wrong with post 1?") and an account's own text ("a shorter version just
  for @handle", "use the shared text again for Threads").
- Show scheduled posts, dated drafts and free slots in the Plan tab beside a Studio
  chat. Calendar shows the full publishing plan; its
  List mode has Drafts, Scheduled and Published tabs and the Archive. The post editor supports recurring scheduled posts,
  tags and account-specific network settings, including X Communities.
- Share a read-only post preview without a login through the Calendar post menu.
  Filter Calendar posts by tags. Analytics (/analytics) shows each channel's saved data:
  top posts, best posting hours, formats and follower changes today, yesterday or over 7 days to 1 year{sold(", as far back as the plan reads")};
  available metrics depend on the platform, not guaranteed views.
- Keep channel data for {archive}: connecting a channel saves, free and once, its posts
  from the last 90 days (up to 200) with their counts, the comments under the last
  week's posts and its follower count. A refresh updates them{sold("")}. Refresh now
  is a button on the channel's Channel data tab (Settings → Channels, open the channel) and on Analytics:
  each press reads the network again, at any time; opening either page never refreshes. Data over an hour old
  is also refreshed{sold(", (under an hour old it is read free),", " (under an hour old it is read as it is)")} when this chat answers a question about the user's numbers,
  top posts or replies, or when a connected AI app allowed to refresh reads it; the chat
  also refreshes when asked to. Showing or searching past posts and writing posts read
  the saved data as it is. Nothing refreshes on a schedule; LinkedIn has no data to
  refresh.
- Writing profile: from 10 saved posts a channel has one (tone, length, emoji, hashtags,
  example posts) on its Channel settings tab; the user can edit it{sold(", rebuilding it costs 1 credit")},
  and drafts follow it while "Fit drafts to this channel's past posts" is on.
- A Studio chat started from the Studio input can read the saved posts with their
  dates and numbers, comments, performance, calendar and free slots, and search the web
  before writing.
- Connect ChatGPT, Claude and other compatible AI apps in Settings → AI agents (/settings/ai-apps) to read channel data,
  draft, schedule and publish on {publishing}, and answer received
  replies on {replies}.
  Each app has its own permissions, pause switch and optional manual publish approval.
- Connect Social Scraper (searches social media and reads public posts, comments, profiles and videos on 17 networks), Notion, Canva, Airtable, Miro, Trello, beehiiv, Descript, Zapier, Higgsfield, HeyGen, Suno, ElevenLabs, MiniMax, Make,
  ClickUp, monday.com, Readwise, WordPress.com, Webflow, Wix, Granola, Fireflies, Cloudinary, Apify or any MCP server in Settings →
  Connectors (/settings/connectors): each is ready in every chat, which reads the user's material there (by
  @name or when a request needs it) and writes there only after the user approves its card.
- Follow RSS/Atom feeds in Settings → Feeds: new articles become drafts for selected
  accounts, or join their queue when that feed's automatic mode is enabled.
- Send notifications to Telegram, configured in Settings → General → Notifications; Telegram
  cannot drive Postory. {_SUPPORT_IS}

Postory checks, scores and repairs no account (restriction or ban checks, profile scores,
following cleanup, appeals){_CHECKS_AT}.

{plans_lines()} {chat_prices_line()}

## Rules when the user asks about Postory
- Answer ONLY from the list above. If something is not on it, say you're not certain{_PASS_IT_ON} — never guess a feature, a limit, a partnership, an
  integration, or a support channel into existence.
- NEVER name or recommend a competing product. If Postory cannot do what they need, say
  so plainly and {_POINT_AT}; that is the only support channel.
- Never claim a partnership, certification or official status with any platform.
- When a user says something is broken or asks for a human, {_GIVE_THEM}
  and tell them what to include (their account handle and what they tried).
- Never describe Postory as writing in the user's voice or style or as checking or fixing
  accounts; say one post goes to every network (split or cut only where a network's limit
  needs it), and drafts to each channel from its saved posts.
"""


def _built(viewer: Any) -> str:
    with acting_for(viewer):
        return build_product_facts()


#: Anyone ``preview_access`` lets see the networks in preview.
_PREVIEW_VIEWER = SimpleNamespace(is_admin=False, is_app_reviewer=True)

# Kept deliberately short. This is a fact sheet, not marketing copy — every line
# a model has to wade through is a line it can misread. Built once, at import:
# a user without preview access (every static prompt), and an admin or app reviewer.
POSTORY_PRODUCT_FACTS = _built(None)
PREVIEW_PRODUCT_FACTS = _built(_PREVIEW_VIEWER)


def turn_product_facts() -> str:
    """The sheet for whom this turn acts (``registry.acting_user``)."""
    return PREVIEW_PRODUCT_FACTS if preview_access(acting_user()) else POSTORY_PRODUCT_FACTS


def preview_facts_callback(callback_context: Any, llm_request: Any) -> Optional[Any]:
    """A ``before_model_callback`` for an agent whose ``static_instruction`` holds
    ``POSTORY_PRODUCT_FACTS``: in a turn of an admin or app reviewer it becomes
    ``PREVIEW_PRODUCT_FACTS``, so their system prompt is the second cached variant.
    Returns None, so the model call goes on."""
    if not preview_access(acting_user()):
        return None
    system = llm_request.config.system_instruction
    if isinstance(system, str) and POSTORY_PRODUCT_FACTS in system:
        llm_request.config.system_instruction = system.replace(
            POSTORY_PRODUCT_FACTS, PREVIEW_PRODUCT_FACTS, 1)
    return None
