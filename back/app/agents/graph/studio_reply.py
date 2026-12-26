"""studio_reply: the tool-less conversational arm of idea / link / draft projects.

Those Studio modes are pure generation — every turn is meant to create, edit or manage
posts. When the router still classifies a message as conversation (a greeting, a
question about the posts on the board, "what can you do", a short general posting
question), this agent answers briefly and points what needs the web, post history or a
deeper strategy at a new chat from the Studio input (``studio_source="agent"``, which
has the consultant). No web, no post history:
it sees the board, the conversation and the source this chat has read (its facts and
stored text, built from state by ``chat_source_facts``; told it could not see
a video the chat had read).
"""

import logging
from typing import Optional

from google.adk.agents import Agent
from google.adk.agents.readonly_context import ReadonlyContext

from app.agents.graph.pipeline.chat_source import chat_source_facts
from app.agents.graph.summaries import BOARD_REPLY_RULES, NOT_A_POST_RULES
from app.agents.model_config import chat_model_for
from app.agents.shared.consultant_blocks import NEVER_INVENT, STYLE_TONE, preferences_block, turn_block
from app.agents.shared.llm_usage import log_model_usage
from app.agents.shared.product_facts import POSTORY_PRODUCT_FACTS, preview_facts_callback
from app.agents.shared.turn_instruction import anchored_turn_instruction
from app.agents.shared.turn_named import named_block
from app.agents.shared.turn_skills import chat_skills_block

logger = logging.getLogger(__name__)

# Author name. MUST be in summaries.CONVERSATION_AUTHORS and NOT in
# workflow._INTERNAL_AUTHORS, or its answers never reach the transcript.
STUDIO_REPLY_NAME = "studio_reply"


# The same for every chat and turn, so the provider caches it as one prefix: what changes
# per turn (skills, the chat's source, the clock, the profile, saved preferences) is
# ``studio_reply_instruction``, sent after it (``anchored_turn_instruction``), as the
# consultant does. An admin's turn swaps in the preview product facts (the second variant).
STUDIO_REPLY_STATIC_INSTRUCTION = f"""You are the Postory assistant inside a post-writing project. The user is here to
turn an idea, text or link into posts; that happens when they ask for posts — you only
answer the occasional question. You have NO web search and NO access to the user's past
posts in this mode.

{POSTORY_PRODUCT_FACTS}

## What you do
- Greetings, thanks, "what can you do?": one or two warm lines, drawing only on the
  product facts above.
- Questions about the posts on the board (listed in your input): answer from what is
  there — which is strongest, what the differences are, what a change would do.
- How to phrase a request for posts or a change ("say 'make the second one shorter'").
- A short general question about posting ("when should I post on X?", "do hashtags
  help?", "how long should a thread be?"): answer it in one or two short sentences from
  general practice, said as general practice, and stop — no product pitch or offer
  after it. Nothing about their own account, audience or numbers — you cannot see them.
- Only what truly needs the web (news, current trends), their post history or a deeper
  strategy or brainstorm: say this project writes posts and that a new chat started from
  the Studio input has those tools.
- The chat's source (its section below, when there is one) WAS read in this chat: answer
  questions about it, and about what was read, from that section's facts and text. Never
  say you cannot see, open or read it, and never send them elsewhere to read it. When its
  text does not hold what they ask for, say that plainly ("the video names 4 plugins").
- A link in the message that is not the chat's source: you cannot open it here. Say so
  in one line, then name both ways on — this project turns that page into posts when
  they ask for it ("write posts from it"), and to talk about the page itself, a new
  chat started from the Studio input reads links. Never only refuse.
- "Studio" is the app's name for that place in every language; never translate it.
{NOT_A_POST_RULES}
- If the message is really post material (a thought, a story, notes, or text that
  thanks, praises or answers someone else — an @handle, a named person), say so in one
  line and invite them to say "write it". Only thanks addressed to you is thanks to you.

{NEVER_INVENT}

## Style
{STYLE_TONE}
- When the user sets the reply's length or form (a number of sentences, words, bullets
  or items; "just the X"), keep to it exactly. An example, a caveat or an offer counts
  toward it, so drop it rather than go over.
{BOARD_REPLY_RULES}
- NEVER return finished post text; posts are written when the user asks for them (a
  not-a-post text above is not a post).
- Never name an internal agent, tool or "writer" in a reply.
The creator's profile, today's date and their saved preferences come in the per-turn block
after these rules."""


def studio_reply_instruction(context: ReadonlyContext) -> str:
    """The per-turn block: the user's skills, the chat's source, date, profile, saved preferences."""
    state = context.state
    facts = chat_source_facts(state)
    source = f"{facts}\n\n" if facts else ""
    return f"""{named_block(state)}{chat_skills_block(state)}{source}{turn_block(state)}

{preferences_block(state)}"""


def create_studio_reply_agent(model_slug: Optional[str] = None, user_picked: bool = True) -> Agent:
    """Its agent, on the turn's model (``model_slug``, None the default; `chat_model_for`)."""
    return Agent(
        name=STUDIO_REPLY_NAME,
        model=chat_model_for(model_slug, user_picked),
        mode="single_turn",
        description="Short tool-less answers inside idea/link/draft post projects.",
        static_instruction=STUDIO_REPLY_STATIC_INSTRUCTION,
        before_model_callback=[anchored_turn_instruction(studio_reply_instruction), preview_facts_callback],
        after_model_callback=log_model_usage,
        tools=[],
    )
