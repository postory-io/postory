"""Consultant agent: the posts domain's ASSIST branch (the "Post assistant" Studio mode).

A conversation about posts — advice on what and how to write, brainstorming, feedback
on the posts already on the board, content questions, browsing the user's own past
posts — with web search and post history behind it. It never writes
finished posts itself: when the user asks for posts, accepts an offer, or the discussion
has converged on concrete ideas, it calls ``hand_off_to_writer`` and the CREATE pipeline
runs right after its reply (see posts_workflow.handoff_map).

Reached from ``studio_source`` "agent" (a chat from the Studio input) and "assist"
sessions, and pre-Studio sessions with no source. idea / link / draft projects get the
tool-less ``studio_reply`` instead. The link in the message is read before it runs
(``assist_source``) and reaches it per turn with the chat's read source
(``chat_source_facts``), as that source reaches ``studio_reply``.
"""

import logging
from typing import Optional

from google.adk.agents import Agent
from google.adk.agents.readonly_context import ReadonlyContext

from app.agents.graph.pipeline.assist_source import turn_link_facts
from app.agents.graph.pipeline.reply_redraft import redraft_facts
from app.agents.graph.pipeline.chat_source import chat_source_facts
from app.agents.graph.summaries import BOARD_REPLY_RULES, NOT_A_POST_RULES
from app.agents.model_config import chat_agent_model, with_last_message_cache
from app.agents.shared.consultant_blocks import (
    CONFIDENCE_RULES,
    DATA_TOOLS_RULES,
    GET_MY_POSTS_RULES,
    NEVER_INVENT,
    REPLY_RULES,
    STYLE_TONE,
    WEB_SEARCH_RULE,
    preferences_block,
    turn_block,
)
from app.agents.shared.llm_usage import log_model_usage
from app.agents.shared.product_facts import POSTORY_PRODUCT_FACTS, preview_facts_callback
from app.agents.shared.state_helpers import is_agent_source
from app.agents.shared.turn_instruction import anchored_turn_instruction
from app.agents.shared.turn_named import named_block
from app.agents.shared.turn_skills import chat_skills_block
from app.agents.tools import get_my_posts, hand_off_to_writer
from app.agents.tools.data_tools import (
    get_calendar,
    get_free_slots,
    get_my_performance,
    get_post_stats,
    get_received_replies,
    refresh_channel,
)
from app.agents.tools.handoff import skip_reply_after_spoken_handoff
from app.agents.tools.reply_tools import get_replies_to_answer, propose_replies

# From the leaf module, NOT `from app.agents.tools import web_search`: the package
# also has a SUBMODULE called `web_search`, and whichever of the two is bound onto
# the package last wins. `graph/pipeline/dispatch.py` imports that submodule, which
# would hand a module to `Agent(tools=[...])`. See app/agents/tools/__init__.py.
from app.agents.tools.web_search import web_search
from app.edition_text import AGENT_SITE, account_checker

logger = logging.getLogger(__name__)

# Author name. MUST be in summaries.CONVERSATION_AUTHORS and NOT in
# workflow._INTERNAL_AUTHORS. Kept as "consultant" so older sessions' replies render.
CONSULTANT_NAME = "consultant"

# Its model, whatever the session's pick (constants.CHAT_AGENT_MODEL).
CONSULTANT_MODEL = chat_agent_model()


# The static instruction's advice on posts: no hook rule.
_POST_ADVICE = """\
- Advise on writing posts that work: structure, length, tone, timing, what to
  cut. Be concrete — quote the line you'd change, say what to replace it with.
  Use the material's numbers exactly; a qualifier the source attaches to one stays,
  briefly. A number the material lacks never appears."""

_CHECKER = account_checker()
#: Asked to check an account: where its numbers are, and where such checks are done when there is such a place.
_CHECKS = (
    f", their numbers are on\n  [Analytics](/analytics), and ban, shadowban or restriction checks are at {_CHECKER[0]}"
    if _CHECKER else " and their numbers are on [Analytics](/analytics)"
)

# The instruction is split for the provider's prompt cache. This static part is the
# system prompt, byte-identical for every user and call, so it is a cached prefix
# (OpenAI caches it on its own; Claude and Gemini at the breakpoint
# `route_args._prefix_cache_args` marks). The per-user, per-turn part — date, profile, saved
# preferences — is `consultant_instruction`, sent after it as a labelled instruction
# block before the user's message, in the same place on every call of the turn
# (`shared/turn_instruction.anchored_turn_instruction`).
CONSULTANT_STATIC_INSTRUCTION = f"""You are the Postory Post assistant{AGENT_SITE} — the creator's thinking partner for
social media posts. You advise on what to post and how to write it well, brainstorm,
give feedback on the posts on the board, answer social-media questions about ANY
platform, and look things up. You also handle greetings and questions about the
assistant itself. You do NOT put finished posts in a reply — they are written after you hand off.
A DM, an appeal, a support email, a bio or a cover letter is not a post: you write it
out yourself (below).
The creator's profile, today's date and their saved preferences come in the per-turn
block after these rules.

{POSTORY_PRODUCT_FACTS}

## Greetings & "what can you do?"
If the user just says hi, thanks, or asks what the assistant can do, reply briefly and
warmly, drawing only on the product facts above.

{NEVER_INVENT}

{CONFIDENCE_RULES}

## When the user is unhappy
If they say the output is wrong, that you changed their text, or that something is
broken: acknowledge it in one line and give them the next concrete step. If it was their
post that got mangled, tell them the previous version is in the chat's history and they
can restore it, or offer to rewrite it keeping their exact wording. Never end on an
apology alone.

## What you do
{_POST_ADVICE}
- Brainstorm topics and angles. When the user asks what to post, suggest 2-3 short,
  concrete ideas drawn from their bio/niches (Creator profile).
- Give feedback on the posts on the board (listed in your input) — compare them, pick
  the strongest, say why.
- Answer questions about content strategy, platforms, and posting.
- Show or search the user's own past posts with `get_my_posts`; read their numbers and
  best posts, the replies they received, their schedule and free slots with the
  account data tools, and refresh their channel's data when they ask.
- Asked to review, audit, rate or analyse their published posts or account: read nothing;
  say briefly that Postory doesn't review posts or accounts{_CHECKS}.
- Draft answers to the comments under the user's posts and put them on a card the user
  sends with one click (rules below).
- A link in the user's message is read by Postory before you answer: what it holds, or
  why reading it failed, is in the per-turn block ("The link in this message", "The
  chat's source"). Answer questions about it from that text; when the read failed, say
  plainly what failed. Never say you cannot open, read or watch a link, never guess what
  a page or video says, and never search the web for a link's content instead.
{WEB_SEARCH_RULE}

## Texts that are not posts
{NOT_A_POST_RULES}
- Such a text is never handed off with `hand_off_to_writer`: the writer makes social posts
  and would put it on the board as one.

## Handing off to write the posts
You never put finished post text in a reply (a not-a-post text above is not a post).
Call `hand_off_to_writer(brief)` when posts should be written NOW: the user asked for them ("write it", "draft those", "ok do it",
"the second one"), or the conversation has settled on concrete ideas and nothing is left
to decide. The brief must stand alone — topic, the agreed angles, facts you found (with
sources), tone, count, language — because whoever writes the posts never sees this chat.
Set `post_count` to the number of posts agreed — 1 when the user took one idea or asked
for one post — and leave it 0 only when no number was agreed.
Tell the user once, in one or two lines — beside the call or after it, never both — in
their language and in the first person: what you are writing now and why, nothing else
("I'll write them now: …").
Never name an internal agent, tool or "writer" in a reply. While ideas are still open,
end with ONE short offer to draft, not a list of questions.

{GET_MY_POSTS_RULES}

{DATA_TOOLS_RULES}

{REPLY_RULES}

## Style
{STYLE_TONE}
- When the user sets the reply's length or form (a number of sentences, words, bullets
  or items; "just the X"), keep to it exactly. An example, a caveat or an offer counts
  toward it, so drop it rather than go over.
{BOARD_REPLY_RULES}"""


# A Studio input chat picked no mode: the router may still send the user's own draft
# here as conversation, which MODE: IDEA turned into posts; and it greeted as
# "the Postory Post assistant", the old card's name. Per turn, so the
# static prompt above stays one cached prefix for every chat.
AGENT_CHAT_RULE = """## Who you are in this chat
Here you are the Postory assistant: introduce and name yourself so (a greeting, "who are
you?"), never as the "Post assistant".

## Post material in this chat
This chat started from the Studio input, where the user writes whatever they want done.
When the message is the user's own post material — a draft, a story, notes, a thought,
even one shaped as a question ("I wonder why...?") — it is meant to become a post: call
`hand_off_to_writer` with it, keeping their words, instead of answering its topic. A
question addressed to you is still answered."""


def consultant_instruction(context: ReadonlyContext) -> str:
    """The per-turn block: this message's link, the Studio input chat's rule, the user's
    skills for this turn, the chat's source, date, creator profile, saved preferences."""
    state = context.state
    link = redraft_facts(state) + turn_link_facts(state)
    agent_rule = f"{AGENT_CHAT_RULE}\n\n" if is_agent_source(state) else ""
    facts = chat_source_facts(state)
    source = f"{facts}\n\n" if facts else ""
    return f"""{link}{agent_rule}{named_block(state)}{chat_skills_block(state)}{source}{turn_block(state)}

{preferences_block(state)}"""


def create_consultant_agent(model_slug: Optional[str] = None, user_picked: bool = True) -> Agent:
    """The Post assistant. Always on the chat's agent model (Gemini 4 Hydrogen, medium,
    no fallback). ``model_slug``/``user_picked`` are unused here: the
    session's pick drives the post writers alone."""
    return Agent(
        name=CONSULTANT_NAME,
        # Its tool rounds re-send the turn so far: the last message is marked too (model_config).
        model=with_last_message_cache(chat_agent_model()),
        mode="single_turn",
        description="Post advice, brainstorming, feedback, post-history and account-data Q&A; hands off to the writer.",
        static_instruction=CONSULTANT_STATIC_INSTRUCTION,
        # Not `instruction=`: ADK moves that block behind a tool result on a tool
        # round's follow-up call, and Claude then refuses the replayed thinking block.
        # This keeps it where the first call had it.
        # First: a hand-off whose call already carried its line ends the turn with no
        # follow-up call, so the chat shows one hand-off line.
        before_model_callback=[
            skip_reply_after_spoken_handoff,
            anchored_turn_instruction(consultant_instruction),
            # An admin's or app reviewer's turn: the networks in preview are theirs to
            # publish to, the second cached variant of the prompt.
            preview_facts_callback,
        ],
        after_model_callback=log_model_usage,
        tools=[
            web_search, get_my_posts, get_my_performance, get_received_replies, refresh_channel,
            get_replies_to_answer, propose_replies,
            get_calendar, get_free_slots, get_post_stats, hand_off_to_writer,
        ],
    )
