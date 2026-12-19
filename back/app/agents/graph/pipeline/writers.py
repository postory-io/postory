"""Writer agents for the graph pipeline: one model, one run, one post.

Unlike classic writers, these have NO tools — they receive a fully
self-contained brief and return structured content (an edit writer's one
callback only keeps the user's message out of its request; see _brief_only; a create
writer's opens its request with that message; see _turn_message_first). Count enforcement,
char-limit retries, and persistence happen in dispatch code.
"""

import contextvars
import json
import logging
import re
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional

from google.adk.agents import Agent
from google.adk.agents.context import Context
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
from app.agents.shared.constants import scoped_run_id
from app.agents.shared.llm_usage import log_model_usage
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.tools.post_language import clean_language
from app.agents.model_config import WRITER_EFFORT_CAP, get_model_for_agent, loaded_model_slugs
from app.agents.shared.fence import FENCE_NOTE
from app.agents.shared.preference_helpers import PRECEDENCE_LINE

logger = logging.getLogger(__name__)

# User-facing failure reasons per exhaustion category — shared by the create
# and edit fan-out loops (each keeps its own DEFAULT_FAILURE wording). The
# user gets the story that actually happened, not a blanket excuse.
CHAR_LIMIT_FAILURE = "could not fit post within character limit."
FAILURE_REASONS = {
    "char_limit": CHAR_LIMIT_FAILURE,
    "invalid_json": "the AI model kept returning invalid output.",
    "empty": "the AI model kept returning empty content.",
    # Said to the user as it is ("1 failed: <reason>"): the shape in plain words.
    "wrong_shape": "the AI model kept writing one post where a thread was needed, or a thread where one post was.",
    "unwanted_link": "the AI model could not remove an unwanted link from the post.",
}

# Bound every writer LLM attempt. litellm already caps a single OpenRouter call
# at 60s, but a writer node can retry inside ADK, so the node needs its own
# ceiling — otherwise a stuck writer rides out the whole Celery soft limit
# (540s). A timeout surfaces as a catchable failure that the fan-out loops retry
# (NodeTimeoutError -> DynamicNodeFailError).
WRITER_TIMEOUT_SECONDS = 120.0

# Some providers return prose with a clipped JSON wrapper suffix. Never save
# that syntax as publication copy when the fallback accepts plain text.
_JSON_CONTRACT_FRAGMENT_RE = re.compile(
    r'"\s*,\s*"parts"\s*:|"parts"\s*:\s*(?:null|\[)|(?:^|[,{])\s*"?text"\s*:',
    re.IGNORECASE,
)
_CLIPPED_JSON_END_RE = re.compile(r'\\?"\s*\}\s*$')


_STRUCTURED_WRAPPER_SUFFIX_RE = re.compile(
    r'"\s*,\s*"parts"\s*:\s*(?:null|\[[^\]]*\])\s*\}?\s*$', re.IGNORECASE,
)
_STRUCTURED_WRAPPER_PREFIX_RE = re.compile(r'^\s*\{?\s*"?text"\s*:\s*"', re.IGNORECASE)


def _complete_json_example_at_start(content: str) -> bool:
    """A complete leading API example followed by prose is publication copy."""
    try:
        _, end = json.JSONDecoder().raw_decode(content.lstrip())
    except (ValueError, TypeError):
        return False
    return bool(content.lstrip()[end:].strip())


def _complete_terminal_json_example(content: str) -> bool:
    """A quoted API example embedded in prose is not a clipped suffix."""
    for match in re.finditer(r"\{", content):
        if not content[:match.start()].strip():
            continue
        try:
            _, end = json.JSONDecoder().raw_decode(content, match.start())
        except (ValueError, TypeError):
            continue
        if not content[end:].strip():
            return True
    return False


def _mask_complete_json_examples(content: str) -> str:
    """Leave wrapper fragments visible while ignoring complete API examples."""
    decoder = json.JSONDecoder()
    pieces: list[str] = []
    pos = 0
    for match in re.finditer(r"\{", content):
        if match.start() < pos:
            continue
        try:
            _, end = decoder.raw_decode(content, match.start())
        except (ValueError, TypeError):
            continue
        pieces.extend((content[pos:match.start()], "<JSON example>"))
        pos = end
    pieces.append(content[pos:])
    return "".join(pieces)


def _has_contract_fragment(output: WriterOutput) -> bool:
    """Reject a second writer wrapper inside decoded copy, not quoted examples."""
    for content in [output.text, *(output.parts or []), output.link_reply]:
        if not content:
            continue
        if _STRUCTURED_WRAPPER_PREFIX_RE.search(content) and not _complete_json_example_at_start(content):
            return True
        if _STRUCTURED_WRAPPER_SUFFIX_RE.search(content) and not _complete_terminal_json_example(content):
            return True
        try:
            nested = json.loads(content)
        except (ValueError, TypeError):
            continue
        if isinstance(nested, dict) and "text" in nested:
            return True
    return False


#: A writer node name that is no plain re-mangling of its slug → the slug (``_writer_name``'s hashed names).
_HASHED_WRITERS: dict[str, str] = {}


def _writer_name(slug: str) -> str:
    """Keep the classic writer_<safe_slug> naming so product analytics model lookup works. An Ollama model's slug
    (``ollama-subscription-qwen3:14b``, ``…-hf.co/org/m:Q4``: no catalogue row to look up, and often no Python
    identifier, which ADK needs) gets every other character folded to '_' and a short hash of the exact slug, so two
    models never share a node; ``slug_from_writer_name`` reads the slug back from this process's own record."""
    safe = slug.replace("-", "_").replace(".", "_")
    from app.services.llm.local_ai_contracts import server_model_of

    if f"writer_{safe}".isidentifier() and server_model_of(slug) is None:
        return f"writer_{safe}"
    import hashlib
    import re

    name = f"writer_{re.sub(r'[^0-9A-Za-z_]', '_', safe)[:60]}_{hashlib.sha1(slug.encode()).hexdigest()[:8]}"
    _HASHED_WRITERS[name] = slug
    return name


def slug_from_writer_name(name: str) -> str:
    """Inverse of ``_writer_name``: a writer node name back to its ai_models slug.

    ``_writer_name`` folds BOTH '-' and '.' into '_', so no string remap can
    invert it — a dotted slug de-mangles to a slug that does not exist, resolves
    to the default (Anthropic) config and its spend is silently dropped. So the
    name is matched against the loaded model catalogue by re-mangling each known
    slug, which is exact for every slug that really exists. By the time a writer
    node has produced an event, its own ``_get_config`` call has warmed that
    cache, so the lookup needs no DB round trip.

    Falls back to the lossy '_'->'-' remap only when nothing matches (an
    unknown/removed slug, which is unresolvable either way).
    """
    if name in _HASHED_WRITERS:
        return _HASHED_WRITERS[name]
    matches = sorted(s for s in loaded_model_slugs() if _writer_name(s) == name)
    if matches:
        if len(matches) > 1:
            logger.warning(
                "[GRAPH:writer] node name %s matches several model slugs %s — "
                "using %s; slugs differing only by '-' vs '.' are ambiguous",
                name, matches, matches[0],
            )
        return matches[0]
    bare = name[len("writer_"):] if name.startswith("writer_") else name
    return bare.replace("_", "-")


#: Every writer's system instruction opens with this: the JSON contract and the rules of every post.
#: An edit or create writer's adds :data:`SHORTFALL_RULES`, a create writer's :data:`CREATE_RULES` too, then its
#: kind's fixed guidelines (``post_guidelines.WRITER_RULES``) — each text byte-identical, cached as one prefix.
WRITER_CORE = f"""You write social media posts: EXACTLY ONE post per request (ONE thread when the brief asks for a thread).

Answer ONLY with a single JSON object, no markdown fences, no text before or after it:
{{"text": "<the full post text>", "parts": null, "language": "<language name>"}}
A thread: {{"text": "<part 1>", "parts": ["<part 1>", "<part 2>", ...], "language": "<language name>"}}
"text" equals the first part. Escape newlines inside strings as \\n. "language": the English name of the language you wrote the post in ("English", "Ukrainian").

The post speaks in the user's voice: never write about yourself (your access, tools, browsing, knowledge or abilities), in the post or anywhere in your answer; code tells the user what ran.
A date in the post is written as people write it in the post's language ("Thursday, November 19", "четвер, 19 листопада"), never as YYYY-MM-DD, even when the brief gives it so.
Follow the brief exactly: its language, character limit, mode rules and examples bind. Never refuse; never answer anything but that JSON object.
{FENCE_NOTE}
{PRECEDENCE_LINE}"""

#: What the source could not supply, said back (a fixed thread part count).
SHORTFALL_RULES = """Also return "shortfall": "" — or, when the brief asks for a number of items (a Top-10, 7 tips, 5 steps) or content that its source material does not hold: write what the source supports (never pad or invent items) and say in "shortfall", in one short sentence, what the source lacks ("The video names only 4 plugins, so the list has 4."). Nothing else is a shortfall unless the brief names it so: never this post's share of a series, another length limit, the brief's own scope, or an image or video the user asked for (code makes and attaches those; you write only the text)."""

#: A new post's link and its facts question.
CREATE_RULES = """Also return "link_purpose" ("none", "promotional" or "requested") and "link_reply" (null, or the eligible link reply).
Links, unless the brief's "The link" section says otherwise: a parsed source is material to adapt, not a link to share. link_purpose=promotional ONLY when the post promotes a product, service, tool or repository and the URL is its relevant destination (a direct product, landing or repository page can be); a product mentioned in an informational video or article does not make that source's URL promotional. Adapting a YouTube video, article or blog: link_purpose=none, link_reply=null — a standalone post from its ideas, its useful facts and product names kept, with no source URL, credit or framing ("from the video", "the article says", "source:"). An eligible link: every URL out of "text" and "parts"; a short lead in the post's language, a newline, then the URL in "link_reply" (code publishes it as a reply under the post). Never invent a destination URL.
When the brief asks about one specific real occurrence (a release, launch, event, result) and neither it nor its material gives one concrete fact about it, still write the post: a solid one from what is known, inventing no name, date, number, feature or result, nor whether it has already happened (no "it's out", "live now"), and never saying what is not known (no "no details yet"). Then also return "facts_question": one short English question asking for the facts that would make THIS post better (a product launch: what it is, when it launches, what makes it different); the user reads it after the post, so it never names "the brief" or any word of these instructions. Otherwise "facts_question": ""."""


class WriterBrief(str):
    """A brief that names its writer's system instruction (:func:`writer_instruction`): its ``kind`` ("create",
    "edit") and ``rules``, the kind's fixed guidelines (``post_guidelines.WRITER_RULES``) — sent there, once,
    never in the brief. A plain ``str`` brief gets :data:`WRITER_CORE` (a version, a title)."""

    kind: str = "plain"
    rules: str = ""
    #: What the post's facts are closed to (``closed_facts.material``), never sent: the post is checked against it.
    facts: str = ""

    def __new__(cls, text: str, rules: str = "", kind: str = "create", facts: str = "") -> "WriterBrief":
        brief = super().__new__(cls, text)
        brief.rules, brief.kind, brief.facts = rules, kind, facts
        return brief


def writer_instruction(kind: str = "plain", rules: str = "") -> str:
    """A writer's system instruction: :data:`WRITER_CORE` for a version or a title ("plain"); with
    :data:`SHORTFALL_RULES` for an edit ("edit"); with :data:`CREATE_RULES` too for a new post ("create");
    then ``rules``, the kind's fixed guidelines (``post_guidelines.WRITER_RULES``)."""
    blocks = [WRITER_CORE]
    if kind in ("edit", "create"):
        blocks.append(SHORTFALL_RULES)
    if kind == "create":
        blocks.append(CREATE_RULES)
    if rules:
        blocks.append(rules)
    return "\n\n".join(blocks)


def _brief_only(brief: str) -> Callable[[Any, LlmRequest], None]:
    """``before_model_callback``: the model gets the brief and nothing else.

    Up to google-adk 2.14 a scoped single_turn agent's request opened with the
    invocation's ``user_content``, the user's whole message (2.15 drops it, see
    _turn_message_first). Every per-op edit writer of a multi-op turn then read
    the full request: an "English" translate op of "Add English, Ukrainian
    translations." once returned the post plus a Ukrainian version, saved as one
    bilingual copy. Kept explicit so no ADK release can bring
    the message back into an edit writer's request.
    """
    def callback(callback_context: Any, llm_request: LlmRequest) -> None:
        llm_request.contents = [types.Content(role="user", parts=[types.Part(text=brief)])]
        return None
    return callback


# ADK 2.14's ``_SINGLE_TURN_NUDGE``, word for word: it closed the turn message a
# scoped single_turn request opened with.
_SINGLE_TURN_NUDGE = (
    "Important: You will not receive any user replies or clarifications."
    " Complete the task using only the information provided above."
)


def _turn_message_first(turn: types.Content) -> Callable[[Any, LlmRequest], None]:
    """``before_model_callback``: a create writer's request opens with the user's message.

    Up to google-adk 2.14 a scoped single_turn agent's request opened with the
    invocation's ``user_content`` (the turn's message) and a no-replies nudge, then
    its node input (the brief); 2.15 ("single-turn user_content isolation") sends
    the brief alone. Every create writer was written and tuned against the user's
    own words ahead of the brief (its language note, details the plan's brief does
    not carry), so this restores that request as it was.
    """
    lead = types.Content(role="user", parts=[*(turn.parts or []), types.Part(text=_SINGLE_TURN_NUDGE)])

    def callback(callback_context: Any, llm_request: LlmRequest) -> None:
        first = llm_request.contents[0] if llm_request.contents else None
        if first is not None and first.parts and first.parts[0].text == lead.parts[0].text:
            return None  # an ADK that opens with the message again: not twice
        llm_request.contents = [lead, *llm_request.contents]
        return None
    return callback


# Whether the writers run in this context write on a model the user picked (the
# session model they chose in a picker) or on one the system chose for them (the
# composer's default, a post's own model, the first active catalogue row) (a route before OpenRouter may treat the two apart: `direct_routes.claude_model`);
# set around a fan-out by `writer_model_choice`, read by `create_graph_writer`.
_WRITER_MODEL_PICKED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "_WRITER_MODEL_PICKED", default=True
)


@contextmanager
def writer_model_choice(user_picked: bool) -> Iterator[None]:
    """Every writer built inside this block (and the tasks it starts) runs its
    model as the user's pick or the system's (`get_model_for_agent`'s ``user_picked``)."""
    token = _WRITER_MODEL_PICKED.set(user_picked)
    try:
        yield
    finally:
        _WRITER_MODEL_PICKED.reset(token)


def _route_recorder(routes: list[str]) -> Callable[[Any, Any], None]:
    """``after_model_callback``: keeps the ``llm_route`` each response was answered on
    (stamped by `RetryingLiteLlm`), for `run_writer_attempt` to name the row that wrote."""
    from app.agents.retrying_llm import ROUTE_METADATA_KEY

    def callback(callback_context: Any, llm_response: Any) -> None:
        route = (getattr(llm_response, "custom_metadata", None) or {}).get(ROUTE_METADATA_KEY)
        if isinstance(route, str) and route:
            routes.append(route)
        return None

    return callback


def written_slug(out: Optional[WriterOutput], asked: str) -> str:
    """The model slug a post written from ``out`` is stamped with: the catalogue row
    that answered when it was not ``asked`` (another model after a mid-turn refusal,
    a failover backup), else ``asked``."""
    return (getattr(out, "_answered_slug", None) if out is not None else None) or asked


def create_graph_writer(
    slug: str,
    brief_only: Optional[str] = None,
    turn: Optional[types.Content] = None,
    routes: Optional[list[str]] = None,
    instruction: Optional[str] = None,
) -> Agent:
    """Build a single-run writer agent for a model slug.

    One path for every model: a LiteLlm/OpenRouter agent with the prompt-enforced
    JSON contract, parsed tolerantly by ``parse_writer_output``. No
    ``output_schema`` here — a writer that misses the contract must degrade to
    "the text is the post", not raise inside the node. ``brief_only``: send the
    model exactly that brief, not the user's message ahead of it. ``turn``: the
    user's message, sent ahead of the brief (a create writer's request).
    ``routes``: each response's answering route is appended to it. ``instruction``: its system
    instruction (:func:`writer_instruction`), :data:`WRITER_CORE` when None.
    """
    if brief_only is not None:
        callback = _brief_only(brief_only)
    elif turn is not None and turn.parts:
        callback = _turn_message_first(turn)
    else:
        callback = None
    from app.services.llm import local_ai

    subscription = local_ai.act_engine(slug, picked=_WRITER_MODEL_PICKED.get())
    return Agent(
        name=_writer_name(slug),
        model=get_model_for_agent(slug, user_picked=_WRITER_MODEL_PICKED.get(), effort_cap=WRITER_EFFORT_CAP),
        mode="single_turn",
        description=f"Writes one social media post using the {slug} model.",
        instruction=instruction or WRITER_CORE,
        timeout=270.0 if subscription else WRITER_TIMEOUT_SECONDS,
        before_model_callback=callback,
        after_model_callback=[log_model_usage, *([_route_recorder(routes)] if routes is not None else [])],
    )


#: Stands in the writer's copy of the user's message for their own text, which the brief's
#: "Source text" section carries whole: the message's words reach the writer once.
SOURCE_POINTER = "[your text — in Source text below]"


_SOURCE_OPEN, _SOURCE_CLOSE = "<source_text>\n", "\n</source_text>"


def _brief_source(brief: str) -> str:
    """The user's own text the brief carries (``briefs.build_brief``'s source_text block), or ""."""
    start = brief.find(_SOURCE_OPEN)
    end = brief.find(_SOURCE_CLOSE, start + len(_SOURCE_OPEN)) if start >= 0 else -1
    return brief[start + len(_SOURCE_OPEN):end] if end >= 0 else ""


def _source_pointed(
    turn: Optional[types.Content], brief: str, language: str = "",
) -> Optional[types.Content]:
    """``turn`` with the text the brief carries as its source (a FROM_TEXT / FORMAT turn's
    text, cut from this message by ``source_span``) replaced by ``SOURCE_POINTER``, so the
    writer reads it once; as given when the message holds no exact copy. ``language``: the
    message's language as the router read it whole (``TURN_LANGUAGE_KEY``), named in the
    pointer — the writer's "language of the user's request" must not change with the cut."""
    span = _brief_source(brief).strip()
    if turn is None or not turn.parts or len(span) < 40:
        return turn
    pointer = f"{SOURCE_POINTER[:-1]}; this message is in {language}]" if language else SOURCE_POINTER
    parts = [
        types.Part(text=p.text.replace(span, pointer)) if p.text and span in p.text else p
        for p in turn.parts
    ]
    if all(a is b for a, b in zip(parts, turn.parts)):
        return turn
    logger.info("[GRAPH:writer] the message's copy of the source (%d chars) pointed to the brief's", len(span))
    return types.Content(role=turn.role, parts=parts)


def batch_creates(state: Any) -> int:
    """The ``create`` actions of the chat v2 batch this run is an action of (``RUN_SCOPE_KEY`` set by its
    executor), else 0."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
    from app.agents.shared.constants import RUN_SCOPE_KEY

    batch = state.get(BATCH_KEY) if state.get(RUN_SCOPE_KEY) else None
    actions = batch.get("actions") if isinstance(batch, dict) else None
    return sum(1 for a in actions or [] if isinstance(a, dict) and a.get("kind") == "create")


def sees_brief_only(state: Any) -> bool:
    """A create writer of a chat v2 batch gets its brief alone, never the user's turn message: the message
    may ask for more than this post (2+ creates: a YouTube post got the AI-made line asked only of the X and
    Threads post beside it; a lone create beside an edit read the edit's ask). Each
    brief is self-contained (the v2 prompt: "the writer sees no chat"); the user's own text is in its Source
    text, the message's language in its OUTPUT LANGUAGE line (``briefs.build_brief``)."""
    return batch_creates(state) > 0


async def run_writer_attempt(
    ctx: Context, slug: str, brief: str, run_id: str, *, brief_only: bool = False,
) -> Optional[WriterOutput]:
    """Run ONE writer attempt under the isolation-scope contract, parsed.

    Centralizes the ADK-fragile call shared by the create and edit fan-out loops:
    a fresh per-slug writer, ``ctx.run_node`` with ``run_id`` doubling as the
    ``override_isolation_scope`` (so each parallel attempt's crafted brief is
    scope-stamped and its LLM contents are filtered to that scope only — writers
    can never see each other's briefs, timing-independent), and tolerant output
    parsing.

    Returns the parsed ``WriterOutput``, or ``None`` when the model's reply was
    unparseable. Propagates whatever ``ctx.run_node`` raises — the caller owns the
    retry / exhaustion / feedback policy (which differs per branch).
    ``brief_only``: the model sees this brief alone, never the user's turn
    message (an edit op's brief is the one instruction it must apply).
    The user's own text the brief carries as its source is pointed to in the turn message.
    A :class:`WriterBrief` names the writer's system instruction; a plain ``str``: :data:`WRITER_CORE`.
    """
    from app.services.sessions.stub_turn import stub_writer_output

    canned = stub_writer_output(ctx.state)  # a dev stub's writer output (stub_turn.py), no model
    if canned is not None:
        return canned
    # The turn's message, read from the calling node: ADK 2.15 clears it inside a
    # scoped single_turn agent (_turn_message_first).
    from app.agents.graph.pipeline.edit_first import writer_turn

    brief_only = brief_only or sees_brief_only(ctx.state)
    turn = None if brief_only else _source_pointed(
        writer_turn(ctx.state, getattr(ctx, "user_content", None)), brief,
        str(ctx.state.get(TURN_LANGUAGE_KEY) or ""))
    routes: list[str] = []
    instruction = writer_instruction(brief.kind, brief.rules) if isinstance(brief, WriterBrief) else WRITER_CORE
    writer = create_graph_writer(slug, str(brief) if brief_only else None, turn, routes, instruction)
    run_id = scoped_run_id(ctx.state, run_id)  # an action of a chat v2 batch: its own ids
    raw = await ctx.run_node(
        writer, brief, run_id=run_id, override_isolation_scope=run_id
    )
    parsed = parse_writer_output(raw)
    if parsed is not None and routes:
        from app.services.agent_turn_model import answered_slug

        answered = answered_slug(routes[-1], slug)
        if answered and answered != slug:
            logger.info(f"[GRAPH:writer] {run_id}: asked {slug}, written by {answered} ({routes[-1]})")
            parsed._answered_slug = answered
    return parsed


def _link_reply(value: Any) -> Optional[str]:
    """A writer's ``link_reply``: its text, or None for null, empty or a "null" token."""
    if not isinstance(value, str) or value.strip().casefold() in {"", "null", "none"}:
        return None
    return value.strip()


def parse_writer_output(raw: Any) -> Optional[WriterOutput]:
    """Tolerantly parse a writer node's output into WriterOutput.

    Accepts a WriterOutput, a dict, or a string containing JSON (possibly
    wrapped in code fences or prose). Returns None when unparseable.
    """
    if raw is None:
        return None
    if isinstance(raw, WriterOutput):
        return None if _has_contract_fragment(raw) else raw
    if isinstance(raw, dict):
        try:
            output = WriterOutput(**{
                **raw, "language": clean_language(raw.get("language")),
                "link_reply": _link_reply(raw.get("link_reply")),
                "link_purpose": raw.get("link_purpose"),
            })
            return None if _has_contract_fragment(output) else output
        except Exception:
            return None
    if isinstance(raw, str):
        text = raw.strip()
        # Strip markdown code fences
        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        # Scan object starts. A greedy {...} regex can swallow a valid JSON
        # object when prose contains an earlier {name}.
        decoder = json.JSONDecoder()
        first_brace = text.find("{")
        for match in re.finditer(r"\{", text):
            try:
                data, end = decoder.raw_decode(text, match.start())
            except (ValueError, TypeError):
                if match.start() == first_brace and (
                    text.startswith("{") or _STRUCTURED_WRAPPER_PREFIX_RE.search(text[match.start():])
                ):
                    logger.warning("[GRAPH:writer] malformed outer JSON wrapper rejected")
                    return None
                continue
            if isinstance(data, dict) and "text" in data:
                remainder = text[:match.start()] + text[end:]
                if _JSON_CONTRACT_FRAGMENT_RE.search(_mask_complete_json_examples(remainder)):
                    logger.warning("[GRAPH:writer] JSON fragment around embedded object rejected")
                    return None
                # A text-only API example inside a sentence is copy. A leading
                # object or full writer contract is the answer even with a
                # model's extra sign-off around it.
                full_contract = "parts" in data and set(data) <= {
                    "text", "parts", "language", "link_reply", "link_purpose", "shortfall", "missing_facts",
                    "facts_question", "slides", "slide_style", "title", "tags"}
                inline_example = (match.start() > 0 and not full_contract
                                  and not text[:match.start()].rstrip().endswith((':', '\n')))
                if inline_example:
                    continue
                try:
                    output = WriterOutput(**{
                        "text": data.get("text"), "parts": data.get("parts"),
                        "language": clean_language(data.get("language")),
                        "link_reply": _link_reply(data.get("link_reply")),
                        "link_purpose": data.get("link_purpose"),
                        "shortfall": data.get("shortfall"),
                        "missing_facts": data.get("missing_facts"),
                        "facts_question": data.get("facts_question"),
                        "slides": data.get("slides"), "slide_style": data.get("slide_style"),
                        "title": data.get("title"), "tags": data.get("tags"),
                    })
                except Exception:
                    continue
                if _has_contract_fragment(output):
                    logger.warning("[GRAPH:writer] nested JSON wrapper fragment rejected")
                    return None
                return output
        # An incomplete wrapper is a failed JSON attempt even when it starts
        # with post-like prose. Let the caller retry instead of persisting the
        # model's schema tokens as part of the user's post.
        masked = _mask_complete_json_examples(text)
        if _JSON_CONTRACT_FRAGMENT_RE.search(masked) or (
            _CLIPPED_JSON_END_RE.search(masked) and "{" not in masked
        ):
            logger.warning("[GRAPH:writer] JSON wrapper fragment rejected")
            return None
        # Last resort: a non-empty plain-text reply is treated as the post itself
        # (some OpenRouter models ignore the JSON contract entirely).
        # A reply opening with '{' or '[' is a FAILED JSON attempt, not prose:
        # accepting it would publish the model's own JSON as the post body (a
        # thread writer answering with just the parts array hits the '[' case).
        if text and not text.startswith(("{", "[")):
            logger.warning("[GRAPH:writer] non-JSON writer reply accepted as plain text post")
            return WriterOutput(text=text, parts=None)
        return None
    return None
