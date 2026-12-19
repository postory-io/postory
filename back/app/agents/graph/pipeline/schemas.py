"""Pydantic schemas for the posts pipeline (planner/writer structured outputs)."""

from typing import ClassVar, Literal, Optional, get_args

from pydantic import BaseModel, Field, PrivateAttr, field_validator
from pydantic.json_schema import SkipJsonSchema

from app.agents.graph.pipeline.plan_actions import (
    IMAGE_ASPECT_DESCRIPTION, IMAGE_EXAMPLE_PHOTOS_DESCRIPTION, IMAGE_PHOTOS_DESCRIPTION, EditImageFields,
    PlanActionFields, _photo_numbers, clean_aspect,
)
from app.agents.graph.pipeline.plan_actions import IMAGE_EACH_POST_DESCRIPTION, IMAGE_PROMPTS_DESCRIPTION, ImagePrompts
from app.agents.shared.networks import canonical_platform, every_destination_platform

# LLMs (notably gemini-flash) sometimes fill an optional string field with the
# literal token "null"/"none" instead of leaving it empty. For an `error` field
# that gates a whole branch (edit/manage/thread dispatch check `if plan.error`),
# a stray "null" aborts a perfectly good plan and surfaces "null" to the user.
# Normalize these tokens to "" so only a REAL error message counts.
_NULLISH_TOKENS = {"", "null", "none", "nil", "n/a", "na", "undefined"}


def _clean_error_value(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, str) and v.strip().lower() in _NULLISH_TOKENS:
        return ""
    return v  # type: ignore[return-value]


# Every registry network, a preview one too, then the writing-only ones, fixed at import (shared/networks); whether
# this turn's user may write for one is ``validated_destination``'s call-time check.
DestinationPlatform = Literal[every_destination_platform()]  # type: ignore[valid-type]
DESTINATION_DESCRIPTION = (
    "Platform the finished output will be published on, ONLY when the user asks for it "
    "('a Threads post', 'for Bluesky', 'adapt it to Bluesky', 'publish to Threads', 'a tweet'). "
    "null when the platform is the post's subject or audience ('about why I left Bluesky', "
    "'tips for Bluesky beginners', 'why my Threads posts get no reach'), or when unsure."
)


def _clean_quote(v: object) -> str:
    """A quote field: a string, with "null"/"none" tokens read as empty."""
    cleaned = _clean_error_value(v)
    return cleaned.strip() if isinstance(cleaned, str) else ""


QUOTE_NOTE = (
    "copied VERBATIM from the User message (or the Assistant brief), a few words only; "
    "empty when those sections do not say it"
)


# What a length's number counts. "at most 5 words" for the first line was read as a
# 5-character limit on the whole post, and the post became "Walk.". Code applies a character
# length only when the planner says it counts the WHOLE post's characters.
LengthCounts = Literal["", "post_characters", "piece_characters", "words", "other"]
LENGTH_COUNTS_DESCRIPTION = (
    "What the number of a length the user names counts: 'post_characters' ONLY for characters or "
    "symbols of the WHOLE post (each part of a thread) — 'under 120 characters', 'about 200 chars', "
    "'max 280 symbols'; 'piece_characters' for characters of ONE piece only (a hook, the first or last "
    "line, a call to action, a title); 'words' for a number of words ('at most 5 words', 'exactly 7 "
    "words'); 'other' for sentences, lines, bullet points or any other unit; empty when no length is "
    "named. Code applies a character length only with 'post_characters'."
)


# A length change with no number ("a bit shorter"); edit_length.relative_target sizes it.
RelativeLength = Literal["", "a_bit_shorter", "shorter", "much_shorter", "a_bit_longer", "longer", "much_longer"]


def clean_length_counts(v: object) -> str:
    value = v.strip().casefold() if isinstance(v, str) else ""
    return value if value in get_args(LengthCounts) else ""


def _clean_destination(v: object) -> Optional[str]:
    """Tolerate case, aliases ("twitter"), spaces and stray tokens: unknown means none."""
    if not isinstance(v, str):
        return None
    name = canonical_platform("".join(v.split()))
    return name if name in get_args(DestinationPlatform) else None


class HistoryRequest(BaseModel):
    """Planner's request to fetch the user's own account data as source material.

    top: the period's numbers and best posts by engagement (date_from/date_to, else the last
    30 days); received: the newest replies under the user's posts (limit up to 10).
    """

    mode: Literal["recent", "search", "by_date", "top", "received"]
    query: str = ""
    limit: int = 10
    date_from: str = ""
    date_to: str = ""


class PostPlan(PlanActionFields):
    """The creation planner's structured decision."""
    # Its placement and image-ask fields: ``plan_actions.PlanActionFields``.

    # Over Anthropic's grammar size in one request: a route that cannot take it
    # whole answers it in parts cut here — the placement fields, the writing plan, the image
    # and destination asks — packed into as few requests as fit (`direct_routes.answer_in_parts`).
    GRAMMAR_PARTS_FROM: ClassVar[tuple[str, ...]] = ("sub_mode", "media_request")

    sub_mode: Literal["CREATE", "FROM_TEXT", "FROM_LINK", "FORMAT"] = "CREATE"
    brief: str = Field(
        description="Self-contained writing instruction for the writer: topic, angle, "
        "key points, and any user requirements. Name the subject itself, also on a bare "
        "retry ('again'): the writer sees no conversation. Do NOT include the source text itself."
    )
    # The quote comes before the count it names: the model finds this turn's words
    # first, then reads the number from them. Asked for after the count, it left both
    # the flag and the quote empty for "Make a post from this video <link>" in a chat
    # with earlier turns, and the turn made the default three posts.
    count_quote: str = Field(
        default="",
        description="Fill this FIRST: the words that name the post count ('3 posts', 'a post', "
        "'another one', 'same again', 'напиши пост'), copied VERBATIM from the User message, the "
        "Assistant brief or, for new posts they give no number for, a user skill ('Write 3 posts'); "
        "empty when none of them says it; the exact span with any words "
        "inside it kept ('2 short posts', not '2 posts'). 'Make a post from this video <link>' "
        "quotes 'a post'; 'pick the strongest angle and write it up' quotes 'the strongest angle' "
        "(one chosen angle is one post).",
    )
    count: int = Field(
        default=0,
        description="Posts requested per language: the number count_quote names ('a post' is 1). "
        "0 = use the default (count_quote empty), or pure removal.",
    )
    count_explicit: bool = Field(
        default=False,
        description="True for a named post count (count_quote set: 'a post' names one), one more post, "
        "a single post written then "
        "shortened to its final form for the same destination (not when two platforms "
        "are named or both versions are kept), selected-post "
        "replacement, or pure removal. Otherwise false; see planner instructions.",
    )
    # The reply calls several posts "options to choose from" only on this field: a
    # digits-only read of count_quote took "three posts" for no number.
    count_is_options: bool = Field(
        default=False,
        description="True ONLY when the user asked for several posts as takes to choose from "
        "WITHOUT naming a number: 'some options', 'a few posts', 'variants', 'posts about X', "
        "'кілька варіантів'. False for a named number in any language or form ('3 posts', "
        "'three posts', 'три пости'), for one post, and when no count is asked.",
    )
    archive_first: Literal["none", "selected", "all"] = "none"
    adds_details: bool = Field(
        default=False,
        description="True when a 'Last turn's posts' section is present and the User message "
        "only adds details, facts or corrections to the subject of those posts — no new topic, "
        "no new posts asked for: code rewrites those posts with the details. With a SELECTED "
        "post and archive_first=selected: true when the User message only ADDS to it (a link "
        "per item, a line, an item) and asks for no other change: code keeps its every word.",
    )
    is_thread: bool = False
    thread_parts: Optional[int] = Field(
        default=None, description="Exact part count ONLY when the user named one."
    )
    slides: Optional[int] = Field(
        default=None,
        description="Slides per post when each post is a carousel or slide deck ('a 6-slide "
        "carousel'; 6 when no number is named): a carousel is ONE post, its slides are never a "
        "post count. Null otherwise.",
    )
    slides_quote: str = Field(
        default="",
        description=f"With slides: the words asking for the carousel or slides ('an Instagram carousel', "
        f"'5 slides'), {QUOTE_NOTE}. A skill never asks for one.",
    )
    slide_media: Literal["draw", "photos", "text"] = Field(
        default="draw",
        description="With slides: draw = each slide an AI image with its words on it (the default); photos = "
        "the user's own photos this message sent or named are the slides ('a carousel from these photos'); "
        "text = only when the user asks for text slides or a caption-only carousel.",
    )
    web_search_query: Optional[str] = Field(
        default=None,
        description="Set ONLY when the user explicitly asked to search/research the web.",
    )
    history_request: Optional[HistoryRequest] = Field(
        default=None,
        description="Set ONLY when the user explicitly asked to use their own past posts, "
        "their best/top posts or numbers (mode top), or the replies they received (mode received).",
    )
    user_char_limit: Optional[int] = Field(
        default=None, description="Set ONLY when the user explicitly requested a character limit."
    )
    char_limit_quote: str = Field(
        default="",
        description=f"The words that request user_char_limit ('under 200 characters'), {QUOTE_NOTE}.",
    )
    user_char_target: Optional[int] = Field(default=None, description="ONLY an APPROXIMATE length per "
        "post the user names ('~195 chars', 'about 200 characters'); a maximum is user_char_limit.")
    char_target_quote: str = Field(default="", description="The words that request user_char_target, "
        f"with the number ('~195 chars'), {QUOTE_NOTE}.")
    length_counts: LengthCounts = Field(default="", description=LENGTH_COUNTS_DESCRIPTION + " "
        "user_char_limit and user_char_target hold only with 'post_characters'.")
    source_start: str = Field(default="", description="FROM_TEXT/FORMAT: the first 6-10 words of the "
        "user's own text, copied exactly; code takes the text from their message.")
    source_end: str = Field(default="", description="FROM_TEXT/FORMAT: the last 6-10 words of the "
        "user's own text, copied exactly.")
    source_text: str = Field(
        default="",
        description="The user's own raw text to transform, verbatim, for FROM_TEXT/FORMAT sub-modes: "
        "only the words they meant to appear in the post. Their instructions about the post (tone, "
        "length, style, emojis, hashtags, platform, count: 'short, direct, no emojis', 'for "
        "LinkedIn') stay out of it and go in brief. Empty when it runs over 300 characters: "
        "source_start and source_end name it.",
    )
    keep_wording: bool = Field(
        default=False,
        description="True ONLY when the user asks for their own text (source_text) to be kept as "
        "written; see planner instructions.",
    )
    keep_wording_quote: str = Field(
        default="", description=f"The words that ask for keep_wording ('keep every word'), {QUOTE_NOTE}.",
    )
    # Chat v2 alone (``CreateAction.layout`` off): kept text is saved character for character (``keeps_whole``).
    exact_text: SkipJsonSchema[bool] = False
    # Chat v2 alone: the post takes facts from the chat's link or video (``turn_notes._video_notes_line``).
    from_source: SkipJsonSchema[bool] = False
    closer_to_original: bool = Field(
        default=False,
        description="True ONLY when the User message asks to bring posts already written back toward "
        "the user's own original text: 'closer to my original', 'keep my words', 'use what I wrote'. "
        "False for a new or different version of a post (recreate, redo, regenerate, another "
        "version, try again, 'with Grok 4.7') and for every other request.",
    )
    redo_kind: Literal["new_versions", "correction", "new_subject"] = Field(
        default="new_versions",
        description="What a message that redoes posts already written asks of them: correction = it "
        "corrects how they tell the user's own text, which stays their source ('lead with what I built', "
        "'it was Saturday, not Sunday', 'mention it was free'); new_subject = it gives them another "
        "subject or topic ('recreate posts 1 and 2 about my new course'); new_versions = new or "
        "different versions of the posts themselves (recreate, redo, regenerate, another take, a new "
        "tone, 'with Grok 4.7') and every other message.",
    )
    part_labels: list[str] = Field(
        default_factory=list,
        description="The user's own label before each part of their thread text ('Part 1:'), each "
        "copied verbatim; empty when they wrote none. See planner instructions.",
    )
    closed_facts: bool = Field(
        default=False, description="True ONLY when the user says to invent nothing or use only the facts given.")
    angles: list[str] = Field(
        default_factory=list,
        description="Several posts on one subject: one short, distinct idea per post (post_ideas.LeanPostPlan).",
    )
    post_topics: list[str] = Field(
        default_factory=list,
        description="ONLY when the User message asks for posts on DIFFERENT subjects ('a post about rose "
        "pruning and one about green tea'): each post's own subject, one short phrase per post in their "
        "order (count entries). Empty when every post is on one subject.",
    )
    needs_topic: bool = Field(
        default=False,
        description="True ONLY when the user gave no topic AND the creator profile is empty, "
        "so there is nothing to write about. Never invent a subject instead.",
    )
    topic_from_profile: bool = Field(
        default=False,
        description="True when the User message and brief name no subject and you took the "
        "topic from the Creator profile.",
    )
    facts_question: str = Field(
        default="",
        description="A short question in the user's language for the few facts a post about one "
        "specific real occurrence lacks; said after the draft code writes. Empty when the facts or a "
        "source are given. The user reads it: never a word of these instructions (brief, planner, "
        "writer, source text).",
    )
    output_language: Optional[str] = Field(
        default=None,
        description="Language name the user explicitly said the posts must be in (User message, "
        "Recent conversation or Assistant brief); null otherwise — the language the message is typed in "
        "is never a request. Never from name, handle or bio.",
    )
    output_language_quote: str = Field(
        default="",
        description="The words that NAME output_language ('in Spanish', 'англійською') — a language's name, "
        f"never a verb or other word of a message typed in it, {QUOTE_NOTE}.",
    )
    media_request: Literal["none", "generate", "attach"] = Field(
        default="none",
        description="This message only: generate to make an image, or posts 'with a photo' and no photo of "
        "theirs meant; attach to ask how to add their own media; none for posts about media.",
    )
    image_quote: str = Field(default="", description="With media_request 'generate': the words of the "
        f"User message that ask for the picture ('with an AI image', 'додай картинку'), {QUOTE_NOTE}. A "
        "skill never asks for one.")
    image_prompt: str = Field(default="", description="With media_request 'generate': one sentence in the "
        "'Image prompt language' (output_language when this message sets one) describing the picture itself "
        "(subject, scene, look), never the post's words or a photo, post or image by name. Empty otherwise.")
    image_prompt_verbatim: str = Field(default="", description="With media_request 'generate', ONLY when the User "
        "message asks to send its own image prompt as is ('for the image use exactly this prompt'): that prompt "
        "copied character for character, line breaks too. Empty otherwise.")
    image_prompts: ImagePrompts = Field(default_factory=list, description=IMAGE_PROMPTS_DESCRIPTION)
    image_each_post: bool = Field(default=False, description=IMAGE_EACH_POST_DESCRIPTION)
    image_photos: list[int] = Field(default_factory=list, description=IMAGE_PHOTOS_DESCRIPTION)
    image_example_photos: list[int] = Field(default_factory=list, description=IMAGE_EXAMPLE_PHOTOS_DESCRIPTION)
    image_aspect: Optional[Literal["1:1", "4:5", "9:16", "16:9"]] = Field(default=None, description=IMAGE_ASPECT_DESCRIPTION)
    destination_platform: Optional[DestinationPlatform] = Field(default=None, description=DESTINATION_DESCRIPTION)
    destination_quote: str = Field(default="", description="The words that name destination_platform "
        f"('a Threads post', 'for Bluesky'), {QUOTE_NOTE}.")
    also_destinations: list[DestinationPlatform] = Field(default_factory=list, description="The OTHER "
        "networks the user names for the same post ('for X and Threads': destination_platform x, this "
        "[threads]); destination_quote names them all. Empty otherwise.")
    link_request: Literal["auto", "include", "omit"] = Field(default="auto",
        description="include/omit ONLY for the user's explicit request to add/cite or omit a link; auto otherwise.")
    link_request_quote: str = Field(default="", description=f"The words requesting link_request, {QUOTE_NOTE}.")
    link_in_post: bool = Field(default=False, description="True ONLY when the user asks for the link to "
        "stay in the post itself, not in a reply under it; see planner instructions.")
    link_in_post_quote: str = Field(default="", description="The words that ask for link_in_post "
        f"('keep the link in the post'), {QUOTE_NOTE}.")
    first_comment: bool = Field(default=False, description="True ONLY when the user asks for a first "
        "comment (a comment of theirs under the new post); see planner instructions.")
    first_comment_quote: str = Field(default="", description=f"The words asking for first_comment, {QUOTE_NOTE}.")
    single_post: bool = Field(default=False, description="True ONLY when the user asks for one post INSTEAD of "
        "a thread ('make it one post', 'a single post, not a thread'); see planner instructions.")
    single_post_quote: str = Field(default="", description=f"The words asking for single_post, {QUOTE_NOTE}.")
    # A different text written for each network (``versions.build_versions``); else every network takes the same
    # text, split or cut by code only where its limit needs it. Set by chat v2's create.
    per_network: bool = False

    @field_validator("destination_platform", mode="before")
    @classmethod
    def _normalize_destination(cls, v: object) -> Optional[str]:
        return _clean_destination(v)

    @field_validator("image_aspect", mode="before")
    @classmethod
    def _normalize_image_aspect(cls, v: object) -> Optional[str]:
        return clean_aspect(v)

    @field_validator("also_destinations", mode="before")
    @classmethod
    def _normalize_also(cls, v: object) -> list[str]:
        return list(dict.fromkeys(n for n in map(_clean_destination, v if isinstance(v, list) else []) if n))

    @field_validator(
        "count_quote", "char_limit_quote", "char_target_quote", "output_language_quote",
        "destination_quote", "link_in_post_quote", "link_request_quote", "keep_wording_quote",
        "first_comment_quote", "single_post_quote", "image_prompt", "image_quote", "slides_quote", mode="before",
    )
    @classmethod
    def _normalize_quotes(cls, v: object) -> str:
        return _clean_quote(v)

    @field_validator("length_counts", mode="before")
    @classmethod
    def _normalize_length_counts(cls, v: object) -> str:
        return clean_length_counts(v)

    @field_validator("part_labels", mode="before")
    @classmethod
    def _normalize_part_labels(cls, v: object) -> list[str]:
        return [x.strip() for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []

    @field_validator("facts_question", mode="before")
    @classmethod
    def _normalize_facts_question(cls, v: object) -> str:
        cleaned = _clean_error_value(v)
        return cleaned.strip() if isinstance(cleaned, str) else ""

    @field_validator("slide_media", mode="before")
    @classmethod
    def _normalize_slide_media(cls, v: object) -> str:
        value = v.strip().lower() if isinstance(v, str) else ""
        return value if value in {"photos", "text"} else "draw"

    @field_validator("media_request", mode="before")
    @classmethod
    def _normalize_media_request(cls, v: object) -> str:
        value = v.strip().lower() if isinstance(v, str) else ""
        return value if value in {"generate", "attach"} else "none"

    @field_validator("output_language", mode="before")
    @classmethod
    def _normalize_output_language(cls, v: object) -> Optional[str]:
        cleaned = _clean_error_value(v)
        return (cleaned.strip() or None) if isinstance(cleaned, str) else None


class SlideCopy(BaseModel):
    """One drawn carousel slide's words and picture."""
    # Drawn by ``carousel.py``; checked by ``carousel.valid_slides``, never trusted as written.

    headline: str = ""
    body: str = ""
    scene: str = ""

    @field_validator("headline", "body", "scene", mode="before")
    @classmethod
    def _text(cls, value: object) -> str:
        return " ".join(value.split()) if isinstance(value, str) else ""


class WriterOutput(BaseModel):
    """A writer's product: one post, or one thread when parts has 2+ entries."""

    text: str
    parts: Optional[list[str]] = None
    # A drawn carousel's slides and their one look: ``text`` is then its caption.
    slides: Optional[list[SlideCopy]] = None
    slide_style: str = ""
    # The catalogue row that wrote it when not the one asked (`writers.written_slug`).
    _answered_slug: Optional[str] = PrivateAttr(default=None)
    # The writer's own reading of the language it wrote in, stored on the post so
    # a Recreate can ask for that language explicitly.
    language: Optional[str] = None
    # The reply under the post that carries its one link (a short lead + the URL),
    # null when it has none; code makes it the thread's last part.
    link_reply: Optional[str] = None
    link_purpose: Literal["none", "promotional", "requested"] = "none"
    # Said under the turn's reply: a "top 10" from a source naming 4 said "Created!".
    shortfall: str = Field(
        default="",
        description="When the request or brief asks for a number of items (a Top-10, 7 tips, 5 steps) "
        "or content the source does not hold: write what the source supports and say here, in one short "
        "sentence, what it lacks ('The video names only 4 plugins, so the list has 4.'); or, when a fixed "
        "part count within the character limit cannot hold every asked item, how many it holds and that more "
        "parts would fit them all ('2 parts of 280 characters hold 8 of the 50 states; ask for more parts to "
        "fit them all.'). Empty otherwise, and for a post's share of a series, any other length limit or the "
        "brief's own scope.",
    )

    # A writer that wrote no post because it found no fact about the one occurrence (
    # a post that was the AI's disclaimer was saved and charged). The instruction no longer asks
    # for it — the draft comes first — but a writer that still returns it with no
    # text is sent back once to draft, then the turn asks, free (post_runs).
    missing_facts: bool = Field(
        default=False,
        description="True when you return no text because the brief gives no fact about the one "
        "real occurrence it asks about.",
    )

    # Said after the draft (as the planner's).
    facts_question: str = Field(
        default="",
        description="When the brief asks about one specific real occurrence and gives no concrete fact "
        "about it: the post is still written from what is known, and this is one short question asking "
        "for the facts that would make it better (a product launch: what the product is, when it "
        "launches, what makes it different). The user reads it after the post: never a word of these "
        "instructions (brief, planner, writer, source text).",
    )

    # Asked only when the post goes to a network whose posts carry a title (YouTube's video,
    # a Pin: ``network_titles``); code fits both to each network's settings model.
    title: Optional[str] = None
    tags: Optional[list[str]] = None

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, value: object) -> Optional[str]:
        if not isinstance(value, str) or value.strip().casefold() in {"", "null", "none"}:
            return None
        return value

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, value: object) -> Optional[list[str]]:
        if not isinstance(value, list):
            return None
        return [item for item in value if isinstance(item, str) and item.strip()] or None

    @field_validator("facts_question", mode="before")
    @classmethod
    def _facts_question(cls, value: object) -> str:
        return " ".join(value.split())[:300] if isinstance(value, str) else ""

    @field_validator("missing_facts", mode="before")
    @classmethod
    def _missing_facts(cls, value: object) -> bool:
        return value is True or (isinstance(value, str) and value.strip().casefold() == "true")

    @field_validator("shortfall", mode="before")
    @classmethod
    def _shortfall(cls, value: object) -> str:
        return _clean_quote(value)

    @field_validator("slides", mode="before")
    @classmethod
    def _slides(cls, value: object) -> Optional[list]:
        if not isinstance(value, list):
            return None
        return [item for item in value if isinstance(item, (dict, SlideCopy))] or None

    @field_validator("slide_style", mode="before")
    @classmethod
    def _slide_style(cls, value: object) -> str:
        return " ".join(value.split()) if isinstance(value, str) else ""

    @field_validator("link_purpose", mode="before")
    @classmethod
    def _link_purpose(cls, value: object) -> str:
        return value if value in ("promotional", "requested") else "none"


_ID_WRAPPERS = "'\"`[]() "


class EditOperation(BaseModel):
    """One edit op resolved by the edit planner."""

    post_id: str
    # "polish" is listed first on purpose: it is the safe default of the pair.
    # Until it existed every edit was a "rewrite", so asking for a typo fix or a
    # grammar pass returned a post the user had not written — the single most
    # expensive failure mode this branch has.
    op: Literal["polish", "rewrite", "translate", "retitle", "replace"] = Field(
        description="polish = apply the named change and keep the user's own wording; "
        "rewrite = replace the post with a different version, including a rewrite in another language; "
        "translate = ADD a NEW translated copy while preserving the original post; "
        "retitle = write a new title and/or tags for the post (its 'title' / 'tags' lines), its text unchanged; "
        "replace = the User message itself gives the post's WHOLE new text ('set the Threads text to: …'): stored "
        "as written, no writer — instruction holds that text alone. Swapping a word, phrase or line INSIDE the post "
        "('replace A with B') is polish with edit_reach 'part', never replace."
    )
    # A post for a network whose posts carry a title (network_titles) can have it rewritten.
    title_tags: Literal["none", "title", "tags", "both"] = Field(
        default="none",
        description="Which of the post's title and tags the user asks to rewrite: always set with "
        "op=retitle; with polish or rewrite only when they ask for a new title or tags along with the "
        "text change; 'none' otherwise (a text edit keeps them).",
    )

    @field_validator("title_tags", mode="before")
    @classmethod
    def _normalize_title_tags(cls, v: object) -> str:
        return v if v in ("title", "tags", "both") else "none"
    instruction: str = Field(
        description="Self-contained edit instruction for the writer (resolve all references); with "
        "op=replace, the whole new text alone, copied verbatim from the User message (nothing added or reworded, "
        "never the message around it)."
    )
    target_language: str = Field(
        default="", description="Required for op=translate: the target language name."
    )
    change_note: str = Field(
        default="", description="2-6 English words naming the change this op asks for, for the "
        "user's reply ('shorter hook', 'added emojis', 'fixed a typo'); empty for translate."
    )
    # The result's shape the user named, checked by a model after the writer (edit_shape).
    # Its scope comes first: a shape of an ADDED or single piece ("add 3 bullet points at the end",
    # "a one-sentence CTA") was taken as the whole post's and the post was cut down to it.
    shape_scope: Literal["none", "whole", "piece"] = Field(
        default="none",
        description="Whom a shape the User message names (a number of sentences, lines, bullet points "
        "or words) is for: 'whole' ONLY when the WHOLE resulting post (each part of a thread) is to "
        "have it ('shorten it to one sentence', 'rewrite it as 3 bullet points', 'make it two lines'); "
        "'piece' when it is the shape of something ADDED or of ONE piece of the post — a hook, the "
        "first or last line, a call to action, a list, a P.S. ('add 3 short bullet points at the end', "
        "'add a one-sentence call to action', 'make the first line one sentence'); 'none' when no "
        "shape is named.",
    )
    shape_target: str = Field(
        default="", description="With shape_scope='whole' only: the shape the whole resulting post "
        "is to have, other than a character count, in a few English words ('one sentence', 'two "
        "lines', 'three bullet points'); empty otherwise — a piece's shape goes in the instruction "
        "alone. Code makes and checks the whole post to it."
    )

    @field_validator("shape_scope", mode="before")
    @classmethod
    def _normalize_shape_scope(cls, v: object) -> str:
        return v if v in ("whole", "piece") else "none"

    @field_validator("shape_target", mode="before")
    @classmethod
    def _normalize_shape_target(cls, v: object) -> str:
        text = " ".join(v.split()).rstrip(".") if isinstance(v, str) else ""
        return "" if text.casefold() in _NULLISH_TOKENS else text[:60]

    # An edit that changes PART of a post keeps the rest word for word near the limit
    # (edit_keep); a whole-post rewrite (language, tone, style, length) is briefed as before.
    edit_reach: Literal["whole", "part", "move"] = Field(
        default="whole",
        description="What of the post this op changes: 'part' when it adds, copies, replaces or "
        "changes ONE piece of this post and the rest stays word for word ('add a closing question', "
        "'add emojis', 'add this sentence at the end', 'replace the first line with …', 'copy the "
        "last sentence of post 2 into this one', 'replace A with B' — op=polish); 'move' when this op is one half of a MOVE or SWAP of "
        "text between this post and another post (both ops get 'move'); 'whole' when it rewrites or "
        "reshapes the whole post — another language, tone, style, shorter, longer, fix typos, a new "
        "version — and for op=translate, retitle or replace.",
    )

    @field_validator("edit_reach", mode="before")
    @classmethod
    def _normalize_edit_reach(cls, v: object) -> str:
        return v if v in ("part", "move") else "whole"

    # "a bit shorter" with no number — code measures the post and makes it a target.
    relative_length: RelativeLength = Field(
        default="",
        description="ONLY when the User message asks to make the WHOLE post (or the one network version "
        "this op changes) shorter or longer with NO character number: 'a_bit_shorter' ('a bit / slightly "
        "shorter', 'trim it a little'), 'shorter' ('shorter', 'shorten it'), 'much_shorter' ('much / way "
        "shorter', 'cut it in half'), 'a_bit_longer', 'longer', 'much_longer' the same way up; empty for "
        "no length ask, a character number (user_char_limit), or a length of one piece ('a shorter "
        "hook', 'make the first line shorter'). Code turns it into a character target from the post's "
        "length.",
    )
    # "make it 20% shorter" had no slot (relative_length "", change_note "20% shorter", 243 -> 224).
    relative_percent: int = Field(
        default=0,
        description="ONLY when the User message asks to make the WHOLE post (or the one network version "
        "this op changes) shorter or longer by a PERCENTAGE: the signed percent, negative for shorter "
        "('20% shorter' -> -20, 'cut it by a third' -> 0: use relative_length), positive for longer "
        "('30% longer' -> 30); 0 otherwise. Set it in place of relative_length.",
    )
    relative_length_quote: str = Field(
        default="", description="The words that ask for relative_length or relative_percent ('a bit shorter', "
        f"'20% shorter'), {QUOTE_NOTE}.",
    )

    # QA FIX 2: whether the reply is code's measured lengths is the planner's fact that this op
    # changes the whole post's length, apart from whether its target held: "twenty percent longer"
    # had its percent dropped (no digits in the quote) and the reply said change_note's "20% longer"
    # on a +36% post. Set by code when it drops the target: the direction the planner read.
    _dropped_length_ask: str = PrivateAttr(default="")

    @property
    def dropped_length_ask(self) -> str:
        """"shorter" / "longer" the planner asked for when code dropped its target; "" otherwise."""
        return self._dropped_length_ask

    @field_validator("relative_percent", mode="before")
    @classmethod
    def _normalize_relative_percent(cls, v: object) -> int:
        try:
            value = int(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0
        return value if -95 <= value <= 400 else 0

    @field_validator("relative_length", mode="before")
    @classmethod
    def _normalize_relative_length(cls, v: object) -> str:
        return v if v in get_args(RelativeLength) else ""

    @field_validator("relative_length_quote", mode="before")
    @classmethod
    def _normalize_relative_length_quote(cls, v: object) -> str:
        return _clean_quote(v)

    @property
    def keeps_rest(self) -> bool:
        """The op changes one piece of the post (or moves one between posts): the rest is kept."""
        return self.edit_reach in ("part", "move")

    @property
    def whole_shape(self) -> str:
        """The shape the whole post is to have; '' unless the planner scoped it to the whole post —
        an unscoped shape is never forced on the post (it would cut the post down to a piece)."""
        return self.shape_target if self.shape_scope == "whole" else ""
    # A plain string, empty for none: EditPlan sits at Anthropic's grammar budget
    # and a nullable costs a unit more — the one connection_ids takes.
    network: str = Field(
        default="", description="ONLY when the user asks to change ONE network's version of the "
        "post ('make the LinkedIn version longer', 'shorten it for X only'): that network's name, "
        "lower-case ('x', 'threads', 'bluesky', 'linkedin', or any other the user names, such as "
        "'mastodon') — also one this chat does not post to: code then says the post has no such "
        "version. Code gives that network's accounts their own version and keeps the shared text and "
        "every other account as they are. Empty for a change of the post itself.",
    )
    # A handle narrows a version to that account. One string of ids,
    # not a list: a list costs 2.5 grammar units, past EditPlan's budget.
    connection_ids: str = Field(
        default="", description="ONLY when the user names one or more ACCOUNTS by handle for this "
        "change ('just for @anna_bsky', 'only on my @work X account'): their ids from ACCOUNTS, "
        "comma-separated, with network set to their network. Empty when they name only a network "
        "('the X version': every X account of the post gets it) or none.",
    )

    @field_validator("network", mode="before")
    @classmethod
    def _normalize_network(cls, v: object) -> str:
        # Any network named, as the registry spells it ("twitter" is "x"); one Postory has
        # no account for is kept, so code can say the post has no version there.
        if not isinstance(v, str) or v.strip().casefold() in _NULLISH_TOKENS:
            return ""
        return canonical_platform("".join(ch for ch in v if ch.isalnum())) or ""

    @field_validator("connection_ids", mode="before")
    @classmethod
    def _normalize_connection_ids(cls, v: object) -> str:
        items = v if isinstance(v, (list, tuple)) else str(v or "").replace(";", ",").replace(" ", ",").split(",")
        # The planner can wrap ids in quotes or brackets ("','"); a token with no letter or
        # digit left is no id, so it never becomes an account the edit refuses as not connected.
        tokens = (str(i).strip().strip(_ID_WRAPPERS).strip() for i in items)
        ids = [t for t in tokens if any(ch.isalnum() for ch in t) and t.casefold() not in _NULLISH_TOKENS]
        return ",".join(dict.fromkeys(ids))

    @property
    def account_ids(self) -> list[str]:
        """The accounts ``connection_ids`` names, in order; [] for none."""
        return [i for i in self.connection_ids.split(",") if i]


ErrorCode = Literal["", "post_not_found", "needs_selection", "not_text_edit", "calendar_ask", "out_of_range", "other"]


def _clean_error_code(v: object) -> str:
    value = v.strip().casefold() if isinstance(v, str) else ""
    return value if value in get_args(ErrorCode) else ("other" if value and value not in _NULLISH_TOKENS else "")


def _clean_position(v: object) -> Optional[int]:
    """1-based, or -1 for the last; anything else is no position."""
    try:
        value = int(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return value if value == -1 or value >= 1 else None


class EditPlan(EditImageFields):
    """The edit planner's structured decision."""

    @field_validator(
        "output_language_quote", "destination_quote", "target_quote", "char_limit_quote", mode="before"
    )
    @classmethod
    def _normalize_quotes(cls, v: object) -> str:
        return _clean_quote(v)

    web_requested: bool = Field(default=False, description="True ONLY when the User message explicitly "
        "asks to search, look up or use the web ('use the web', «пошукай в інтернеті»). No search runs "
        "in an edit: still plan the edit; code tells the user.")
    # The card's Add media → From library, and alt text for a post's images.
    # Scalars, not lists: EditPlan sits at Anthropic's grammar budget.
    library_add: int = Field(
        default=0,
        description="The number from 'Your media library' (L2 is 2) of the file to put on a post already on "
        "the board ('add the photo from my library to post 2', 'use my latest library image on it', 'add "
        "the sunset picture from my media'); 0 otherwise — a chat photo is photos_add.",
    )
    alt_text_for: int = Field(
        default=0,
        description="When the User message asks to write, add or set the alt text (image description for "
        "screen readers) of a board post's images ('write alt text for the images on post 2', 'add alt text "
        "to it', 'set the alt of image 1 to …'): the number, from 'Media on the posts', of the ONE image "
        "it names, or -1 for every image of that post; 0 when there is no alt-text ask.",
    )
    alt_text_value: str = Field(
        default="",
        description="With alt_text_for, ONLY when the User message itself gives the alt text's words "
        "('set the alt to: a red bike by the sea'): those words copied verbatim from the User message. "
        "Empty when the user asks you to write it.",
    )

    @field_validator("library_add", mode="before")
    @classmethod
    def _normalize_library_add(cls, v: object) -> int:
        numbers = _photo_numbers([v])
        return numbers[0] if numbers else 0

    @field_validator("alt_text_for", mode="before")
    @classmethod
    def _normalize_alt_text_for(cls, v: object) -> int:
        try:
            value = int(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0
        return value if value >= -1 else 0

    @field_validator("alt_text_value", mode="before")
    @classmethod
    def _normalize_alt_value(cls, v: object) -> str:
        return v.strip() if isinstance(v, str) and v.strip().casefold() not in _NULLISH_TOKENS else ""

    operations: list[EditOperation] = Field(default_factory=list)
    referenced_position: Optional[int] = Field(
        default=None,
        description="When the user names ONE post by its place in the list ('the second post', 'post 2', "
        "'the last one') AS THE ONE TO CHANGE: that 1-based [N] index (-1 = the last), even when it looks "
        "past the end; null otherwise — never a post named only as a model or source (reference_positions).",
    )
    reference_positions: list[int] = Field(
        default_factory=list,
        description="The 1-based [N] indexes of posts the user names ONLY as a model, source or comparison, "
        "not to change ('make this one match post 2', 'like post 2', 'shorter than post 2', 'add the idea "
        "from post 2'); empty when every post named is one to change — a move or swap changes both posts. "
        "Each edit's writer is given these posts' text.",
    )
    scope: Literal["", "all"] = Field(
        default="",
        description="'all' when the user asks to change EVERY existing post now ('rewrite all my posts "
        "in English', 'all my posts'); empty otherwise, including a wish for future posts and 'it', "
        "'all of it', 'the whole thing' (one post: the selected one when a post is selected).",
    )
    target_quote: str = Field(
        default="",
        description="The user's words naming OTHER posts beyond the selected one or the one named by "
        "its place ('both', 'all', 'and the second', 'і пост 3'), copied verbatim from the user message — "
        "for a move or swap between the selected post and another, the words naming that other post "
        "('post 2'); empty when they name none.",
    )
    user_char_limit: Optional[int] = Field(
        default=None,
        description="Set ONLY when the user explicitly requests a character/symbol count (e.g. 'make it under 100 chars').",
    )
    char_limit_quote: str = Field(
        default="",
        description=f"The words that request user_char_limit, with the number ('under 100 chars'), {QUOTE_NOTE}.",
    )
    char_limit_is_max: bool = Field(
        default=False,
        description="True when user_char_limit is only a ceiling the post must stay under ('under 300 "
        "chars', 'max 200', 'keep it below 500'); false when it is the length to reach ('make it 1,000 "
        "characters', 'expand it to 500 chars').",
    )
    length_counts: LengthCounts = Field(default="", description=LENGTH_COUNTS_DESCRIPTION + " "
        "user_char_limit holds only with 'post_characters'.")

    @field_validator("length_counts", mode="before")
    @classmethod
    def _normalize_length_counts(cls, v: object) -> str:
        return clean_length_counts(v)

    output_language: Optional[str] = Field(
        default=None,
        description="Language name explicitly requested for rewriting the current posts; null for translation copies or no language choice.",
    )
    output_language_quote: str = Field(
        default="",
        description=f"The words that name output_language ('in English'), {QUOTE_NOTE}.",
    )
    destination_platform: Optional[DestinationPlatform] = Field(
        default=None, description=DESTINATION_DESCRIPTION,
    )
    destination_quote: str = Field(
        default="",
        description=f"The words that name destination_platform ('a Threads post', 'for Bluesky'), {QUOTE_NOTE}.",
    )

    @field_validator("destination_platform", mode="before")
    @classmethod
    def _normalize_destination(cls, v: object) -> Optional[str]:
        return _clean_destination(v)
    error: str = Field(
        default="",
        description="Set ONLY when the request can't be executed (e.g. the referenced post doesn't exist).",
    )
    error_code: ErrorCode = Field(
        default="",
        description="With error: post_not_found (the post the user means is not in the list), "
        "needs_selection (they must pick a post first), not_text_edit (an image or media ask, not a text "
        "edit), calendar_ask (a schedule, publish, queue or move ask, or an account or network added to "
        "a post the last turn scheduled — code hands it to the calendar), out_of_range, other; empty "
        "when there is no error.",
    )

    @field_validator("error", mode="before")
    @classmethod
    def _normalize_error(cls, v: object) -> str:
        return _clean_error_value(v)

    @field_validator("error_code", mode="before")
    @classmethod
    def _normalize_error_code(cls, v: object) -> str:
        return _clean_error_code(v)

    @field_validator("referenced_position", mode="before")
    @classmethod
    def _normalize_referenced_position(cls, v: object) -> Optional[int]:
        return _clean_position(v)

    @field_validator("reference_positions", mode="before")
    @classmethod
    def _normalize_reference_positions(cls, v: object) -> list[int]:
        items = v if isinstance(v, (list, tuple)) else ([] if v is None else [v])
        return [p for p in (_clean_position(item) for item in items) if p is not None]

    @field_validator("scope", mode="before")
    @classmethod
    def _normalize_scope(cls, v: object) -> str:
        return "all" if isinstance(v, str) and v.strip().casefold() == "all" else ""

    @field_validator("output_language", mode="before")
    @classmethod
    def _normalize_output_language(cls, v: object) -> Optional[str]:
        cleaned = _clean_error_value(v)
        return (cleaned.strip() or None) if isinstance(cleaned, str) else None


class NormalizedPlan(BaseModel):
    """PostPlan after deterministic normalization against session state."""

    plan: PostPlan
    total_posts: int
    languages: list[Optional[str]]  # one entry per language; [None] when unset
    is_thread: bool
    thread_parts: Optional[int]
    char_limit: Optional[int]
    char_limit_desc: Optional[str]
    content_platform: Optional[str] = None
    # True when char_limit is the built-in ceiling rather than something the user
    # or their post format asked for. The writer still gets the length GUIDANCE in
    # that case (a one-liner must not stretch to 500 just because it may).
    char_limit_is_default: bool = False
    # ``lean_length``: the most characters the network delivers per post (a paid
    # X account's 25,000 beside no char_limit), past which nothing is saved; char_limit is the network's, no number
    # of the user's.
    delivery_limit: Optional[int] = None
    char_limit_is_network: bool = False
    char_target: Optional[int] = None  # the user's "~195 chars" per post/part, under a real cap
    # The post format its writer follows ("" none) and the characters it holds the post to, None
    # where they do not hold (``post_format_rules.governing_format``).
    post_format: str = ""
    format_limit: Optional[int] = None
    # The user asked this turn for one post instead of a thread (post_format_rules.single_post_asked): their own
    # words kept are never split into a thread on another account either (versions).
    single_post: bool = False
    recreate_source_text: Optional[str] = None
    # What a typed recreate of the selected post asks to change in it (the
    # planner's brief); None for the Recreate button, whose brief only reads its
    # label and the chat history.
    recreate_request: Optional[str] = None
    thread_refusal_note: str = ""
    # (network_rules): a thread the main account cannot take is another chat account's
    # version (versions.py; parts None: as many as it needs). A first comment asked this
    # turn; first_comment_why: the registry's reason when the network takes none.
    version_thread: bool = False
    version_thread_parts: Optional[int] = None
    first_comment: bool = False
    first_comment_why: str = ""
    # A language an earlier turn named, writing these posts though this turn's
    # command is in another one: finalize names it and how to switch.
    sticky_language: Optional[str] = None
    # Set when the selected account's posting language wrote them: its
    # handle ('' without one), so the line names the account, not an earlier choice.
    sticky_account: Optional[str] = None
    # A new post's link goes in a reply under it (WriterOutput.link_reply);
    # link_in_post: the user asked this turn to keep it in the post instead.
    link_reply: bool = False
    link_in_post: bool = False
    link_request: Literal["auto", "include", "omit"] = "auto"
    source_url: Optional[str] = None
    # The user closed the post's facts (``closed_facts.close_facts``); facts_prior: what the replaced posts' are.
    facts_closed: bool = False
    facts_prior: str = ""
    # The user asked this turn to keep their own text as written (kept_words).
    keep_wording: bool = False
    # Its saved post is checked against the planner's source_text: set only when that copy
    # holds no word more often than one of the user's texts (kept_words).
    keep_wording_checked: bool = False
    # The user's own part labels in it (PostPlan.part_labels, each a span of this turn's
    # message): words the saved parts may keep or leave out.
    keep_wording_labels: list[str] = []
    # The words of the user's message that copy leaves out (turn_quotes.words_left_out):
    # a closing sentence the planner dropped. Said in the reply, never silent.
    keep_wording_left_out: list[str] = []
    # The session's earlier user messages, kept only when the copy is not checked against
    # (keep_wording and not keep_wording_checked): the saved post is read against the
    # user's own message instead, its left-out words said in the reply.
    keep_wording_earlier: list[str] = []
    # The replaced card's board place (post_order.replace_slot): a Recreate of the
    # selected post writes its replacement into it.
    replace_slot: Optional[dict] = None
    # The Recreate button with no post selected: one plan per board post (its own
    # text, language, thread shape, length), one writer each.
    board_recreate: list["NormalizedPlan"] = []
    # Details added to the last turn's posts (PostPlan.adds_details): the ids
    # this turn archives and replaces, and each one's text for its writer to revise.
    regeneration_ids: list[str] = []
    # The posts this turn redoes: the typed ids, else the selected post a Recreate (the
    # card menu's too) replaces — whose batch the new post joins.
    redo_ids: list[str] = []
    # A correction of the user's facts (redo_kind="correction"): this turn's message, kept with
    # each new post as one more correction of its original.
    correction_message: str = ""
    # "Closer to my original" on a post with no original stored: nothing is written.
    original_missing: bool = False
    # "Closer to my original" on several posts, some with no original: those stay, the reply
    # names them.
    original_missing_ids: list[str] = []
    regeneration_counts: list[int] = []
    details_rewrite_ids: list[str] = []
    revise_source_texts: list[str] = []
    # Several posts made one (``RouteDecision.combine_post_ids``): the current
    # text of each, for the one writer to combine; it saw none and said they "were not provided".
    combine_source_texts: list[str] = []
    # A typed request that only adds to the selected post (adds_details on its
    # recreate): the writer keeps every word of recreate_source_text and adds
    # only what was asked — no new shape, no guard against reprinting it.
    adds_to_post: bool = False
    # A carousel (``carousel.resolve_slides``): "draw" (AI slides with their
    # words), "photos" (the user's photos are the slides), "text" (the slides in the
    # caption), "" for none; ``slide_note`` the reply's English line for a clamp or a
    # fallback; ``slide_photos`` photos mode's ordered chat photo numbers.
    slide_mode: str = ""
    slide_note: str = ""
    slide_photos: list[int] = []
    # The slide count the user asked for when the networks clamped it (``plan.slides`` is the
    # clamped one): the writer is told every count in its copy is the clamped one.
    slides_asked: Optional[int] = None
