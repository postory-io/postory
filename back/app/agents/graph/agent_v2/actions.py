"""The typed batch ``chat_agent`` submits with ``apply_actions``.

One action per change, in the order they run, discriminated by ``kind``; each kind's adapter
(``executor.ADAPTERS``) maps it onto the plan today's planner would have written: create onto
``PostPlan`` (+ ``PlanActionFields``, ``adapters.post_plan``), edit and thread onto ``EditPlan`` and
``ThreadEditPlan`` (``edit_adapters``), schedule, publish, manage and image onto ``SchedulePlan``,
``ManagePlan`` and ``ImagePlan`` (``calendar_adapters``); media and data onto the MCP operations' own code
(``media_data_adapters``); choice onto ``create_account_choice``'s (``choice_adapters``); library onto the Media
page's operations (``media_manage_ops``, ``library_adapters``); share and published onto a post's link and
sent-post operations (``review_link_ops``, ``published_post_ops``; ``post_link_adapters``); video onto its offer card
(``video_offer_card``, ``video_adapters``: offered, never made in the turn).

References: ``"2"`` (board post 2) or ``"id:<board id>"``; ``"cal:<post id>"`` (a calendar post,
only as ``find_calendar_posts`` named it); ``"$N"`` (what action N of this batch made: posts, or as a
set_settings value the choice it made).

What the user wants is the agent's read of the whole chat: an action carries no proof of its words (
the answer to the agent's own question was refused as holding no ask for the video). Only a chat made
public or private (``ShareAction``) still shows the words they typed.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union

from pydantic import (BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, WithJsonSchema, field_validator,
                      model_validator)

from app.agents.graph.agent_v2.edition_kinds import NOT_OFFERED
from app.services.backdrops.presets import AS_BACKGROUND as _AS_BACKGROUND, NAMES as _BACKDROPS
from app.edition_text import sold

MAX_ACTIONS = 8
MAX_MESSAGE_CHARS = 600
MAX_POSTS = 10

Ref = str


def _video_number(v: object) -> object:
    """``"2"`` as 2, none as 0, ``"$N"`` as it is."""
    if v is None or v == "":
        return 0
    v = v.strip() if isinstance(v, str) else v
    return int(v) if isinstance(v, str) and v.isdigit() else v


#: A chat video's number. Served as a string: a library video's file id stands there too, and is the number of the
#: chat's Video N by the time the batch is read (``library_videos``).
#: ``"$N"`` stands there too: the video a library save_file action N of the same call saves, a number once it ran.
VideoNumber = Annotated[Union[int, Annotated[str, StringConstraints(pattern=r"^\$\d{1,2}$")]],
                        BeforeValidator(_video_number), WithJsonSchema({"type": "string"})]
#: A field holding the user's own text, not the agent's words for it.
QUOTE = "exactly as the user gives it"
FROM_SKILL = "A skill sets the shape, the user didn't."
MODEL_WORDS = "The model as they wrote it."
MODEL_ONCE = "They want it for this one only."
DAY_ONLY = "at holds a day they named with no hour or part of the day: code asks the hour."
AT_ZONE = "A zone the user names ('15:00 UTC'): IANA name or offset; at is then as they said it, not converted."


def _tier(v: object) -> str:
    """"2k" as the image service names it; the values and what a message may name are the turn's own list
    (``named_settings.settings_block``), never this schema's."""
    return str(v or "").strip().upper()


class _Action(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ImageAsk(BaseModel):
    """A picture the new posts carry, drawn in the turn."""

    model_config = ConfigDict(extra="ignore")
    prompts: list[str] = Field(default_factory=list, description="One sentence per picture: subject, scene, look.")
    each_post: bool = Field(default=False, description="One picture for each new post.")
    aspect: Optional[Literal["1:1", "4:5", "9:16", "16:9"]] = None
    aspect_from_skill: bool = Field(default=False, description=FROM_SKILL)
    model: str = ""
    model_words: str = Field(default="", description=MODEL_WORDS)
    model_once: bool = Field(default=False, description=MODEL_ONCE)
    resolution: str = ""
    from_photos: list[int] = Field(default_factory=list, description="Chat photo numbers the picture is made from.")

    @field_validator("aspect", mode="before")
    @classmethod
    def _aspect(cls, v: object) -> Optional[str]:
        return v if v in ("1:1", "4:5", "9:16", "16:9") else None

    @field_validator("resolution", mode="before")
    @classmethod
    def _resolution(cls, v: object) -> str:
        return _tier(v)


class Place(BaseModel):
    """Where the new posts go once written; none: they stay on the board."""

    model_config = ConfigDict(extra="ignore")
    where: Literal["drafts", "free_slots", "at"]
    publish: bool = Field(default=False, description="True only when they ask to schedule or publish; else drafts.")
    at: list[str] = Field(default_factory=list, description="where=at: local 'YYYY-MM-DDTHH:MM', one per post or one for all.")
    day_only: bool = Field(default=False, description=DAY_ONLY)
    at_zone: str = Field(default="", description=AT_ZONE)
    from_day: str = Field(default="", description="First day allowed, 'YYYY-MM-DD'.")
    until_day: str = Field(default="", description="Last day allowed, 'YYYY-MM-DD'.")


class CreateAction(_Action):
    """New posts, written by the writer from the brief."""

    kind: Literal["create"]
    brief: str = Field(description="The writer's self-contained instruction, never the post itself; no style or "
                       "story that needs personal facts the user did not give.")
    model: str = ""
    model_once: bool = Field(default=False, description=MODEL_ONCE)
    post_type: str = ""
    count: int = Field(default=1, description="Posts to write, 1-10.")
    source: Literal["topic", "my_text", "link", "format"] = Field(
        default="topic", description="topic: written from the brief; my_text: from the user's own text; link: "
        "from a link the user sent; format: the user's text with its typos and grammar fixed and laid out as a "
        "post, every word kept (no writer, brief may be empty).")
    from_source: bool = Field(default=False, description="topic/my_text: its facts come from the chat's link or video.")
    my_text: str = Field(default="", description="my_text/format: the user's text, copied exactly, when under 300 "
                         "characters.")
    my_text_start: str = Field(default="", description="A longer text: its first 6-10 words, copied exactly.")
    my_text_end: str = Field(default="", description="A longer text: its last 6-10 words, copied exactly.")
    url: str = Field(default="", description="source=link: the link, as the user sent it (this message's by default).")
    keep_wording: bool = Field(default=False, description="Keep the user's own text word for word.")
    layout: bool = Field(default=False, description="With keep_wording: they also ask to lay it out (line breaks).")
    replaces: list[Ref] = Field(default_factory=list, description="Board posts these new ones replace (redo).")
    combine: bool = Field(default=False, description="With 2+ replaces: one post written from their texts.")
    replace_all: bool = Field(default=False, description="The user asks to replace every post on the board "
                              "(they confirm the archive with a button).")
    thread_parts: Optional[int] = Field(default=None, description="A thread: its part count (0 = writer picks).")
    single_post: bool = Field(default=False, description="They ask for one post, no thread ('as one single "
                              "post', 'no thread anywhere'; 'a post about X' is not this).")
    per_network: bool = Field(default=False, description="A text written for each network.")
    slides: Optional[int] = Field(default=None, description="A carousel: slides per post.")
    slide_media: Literal["draw", "photos", "text"] = Field(default="draw", description="draw: an AI image each"
                                                           + sold(", paid") + " (slides made from a photo they sent: image.from_photos); "
                                                           "photos: 2+ of their own photos are the slides; text: no "
                                                           "images.")
    angles: list[str] = Field(default_factory=list, description=(
        "Several posts on one subject: one distinct idea each, what it says (never its form), no new facts "
        "about the user; from a link, ideas the page holds (read_link first)."))
    post_topics: list[str] = Field(default_factory=list, description="Posts on different subjects: one per post.")
    char_limit: Optional[int] = Field(default=None, description="A maximum length in characters the user named.")
    char_target: Optional[int] = Field(default=None, description="An approximate length in characters.")
    language: str = Field(default="", description="A language the user names for the posts.")
    networks: list[str] = Field(default_factory=list, description="Networks the user names: each post goes to "
                                "their account on each; empty: \"Write for\".")
    set: str = Field(default="", description="A Set they name (part sets): its accounts and setup.")
    photos: list[int] = Field(default_factory=list, description="Chat photo numbers the posts carry.")
    material_photos: list[int] = Field(default_factory=list, description="Photos only read from: never on the posts.")
    documents: list[int] = Field(default_factory=list, description="Chat documents the posts are written from.")
    photos_each: bool = Field(default=False, description="One post per photo, post i carrying photo i (count: "
                              "the photos').")
    image: Optional[ImageAsk] = None
    closed_facts: bool = Field(default=False, description="The user says invent nothing or only these facts.")
    link: Literal["auto", "include", "in_post", "omit"] = Field(
        default="auto", description="in_post: in its text, at its end.")
    first_comment: bool = False
    web_search: str = Field(default="", description="A web search query, only when they ask to research.")
    place: Optional[Place] = None

    @model_validator(mode="before")
    @classmethod
    def _networks(cls, data: object) -> object:
        """One network given as ``network`` (the field before) or as a bare string: a list of one."""
        if isinstance(data, dict):
            nets = data.get("networks")
            if isinstance(nets, str):
                data = {**data, "networks": [nets] if nets.strip() else []}
            elif not nets and isinstance(data.get("network"), str) and data["network"].strip():
                data = {**data, "networks": [data["network"]]}
        return data

    @field_validator("count", mode="before")
    @classmethod
    def _count(cls, v: object) -> int:
        try:
            return int(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 1


RelativeLength = Literal["", "a_bit_shorter", "shorter", "much_shorter", "a_bit_longer", "longer", "much_longer"]


class EditAction(_Action):
    """A change to posts already written: their text, and the media on ONE post (chat photos, a library
    file, media taken off, alt text; ids from get_post_setup)."""

    kind: Literal["edit"]
    targets: list[Ref] = Field(min_length=1, description="The posts to change.")
    mode: Literal["polish", "rewrite", "translate", "replace", "format"] = Field(
        default="rewrite", description="polish: the named change, other words kept; rewrite: a new version (tone, "
        "length, language); translate: a NEW translated copy beside it; replace: the user's new text, copied "
        "exactly into instruction; format: typos and grammar fixed and laid out, words kept (no instruction, no "
        "media).")
    instruction: str = Field(default="", description="What to change in the text, self-contained; empty for a "
                             "media change alone.")
    model: str = ""
    model_once: bool = Field(default=False, description=MODEL_ONCE)
    from_source: bool = Field(default=False, description="It adds facts from the chat's link or video.")
    photos: list[int] = Field(default_factory=list, description="Chat photo numbers (drawn ones too) to put on "
                              "the post.")
    photos_replace: bool = Field(default=False, description="They replace the photos on it.")
    library_file: str = Field(default="", description="A library file's id to put on the post; \"$N\": "
                              "save_file action N's.")
    library_files: list[str] = Field(default_factory=list, description="Several, in order.")
    part: int = Field(default=0, description="A thread's part the photos or library file go on, from 1; 0: part 1.")
    remove_media: list[str] = Field(default_factory=list, description="Media ids to take off the post.")
    alt_for: str = Field(default="", description="Write alt text for this media id, or \"all\" its images.")
    alt_text: str = Field(default="", description=f"With alt_for: the alt text, {QUOTE}.")
    keeps_rest: bool = Field(default=False, description="Only one piece changes; the rest stays word for word.")
    length: RelativeLength = Field(default="", description="Shorter or longer with no number.")
    length_percent: int = Field(default=0, description="Shorter/longer by a percent: -20 is 20% shorter.")
    char_limit: Optional[int] = Field(default=None, description="A length in characters the user named.")
    char_limit_max: bool = Field(default=True, description="False when char_limit is the length to reach.")
    language: str = Field(default="", description="translate: the language of the copy; rewrite: of the post.")
    network: str = Field(default="", description="Change only this network's version of the post.")

    @model_validator(mode="after")
    def _translate_needs_no_words(self) -> "EditAction":
        """A translation with its language is a whole instruction: left empty, it was refused and cost a second call."""
        if self.mode == "translate" and self.language.strip() and not self.instruction.strip():
            self.instruction = f"Translate this post into {self.language.strip()}."
        return self


class PartOp(BaseModel):
    model_config = ConfigDict(extra="ignore")
    op: Literal["add", "remove", "edit", "reorder", "merge", "delay"] = Field(description=(
        "merge: part and the part after it become one, both parts' media kept (never edit + remove, which "
        "deletes the second part's media)."))
    part: int = Field(default=0, description="remove/edit/merge: the part's number, from 1, as the ops before left "
                      "it.")
    at: int = Field(default=0, description="add: the slot it takes, from 1; 0 = at the end.")
    fragment: str = Field(default="", description="edit: only this piece of the part changes (a point, a sentence, "
                          "the hook), copied exactly from the part; text is then its new words (\"\" removes it). "
                          "Empty: text is the whole part.")
    text: str = Field(default="", description="add/edit: the whole new part, written by you; edit with "
                      "rewrite=true and no length: empty (a writer writes it). merge: the merged part, or empty "
                      "(the two joined as they are).")
    their_words: bool = Field(default=False, description="add/edit: text is words the user wrote in their "
                              "message, copied exactly; false for a post's own text (a split).")
    order: list[int] = Field(default_factory=list, description="reorder: the parts' numbers in their new order.")
    delay_seconds: Optional[int] = Field(default=None, description=(
        "add/edit/delay: wait AFTER the previous part, in seconds; 0 clears, otherwise 60–7200. "
        "Never on part 1. Omitted keeps its wait."))

    @field_validator("delay_seconds")
    @classmethod
    def _delay(cls, value: Optional[int]) -> Optional[int]:
        from app.schemas.post import normalize_delay_seconds

        return 0 if value == 0 else normalize_delay_seconds(value)



class ThreadAction(_Action):
    """A change to the parts of a post: add, remove, edit, merge or reorder parts, the ops in order; a single post
    becomes a thread by adding parts. One account's over-limit version alone split: schedule fix_issues, split."""

    kind: Literal["thread"]
    target: Ref
    ops: list[PartOp] = Field(min_length=1)
    rewrite: bool = Field(default=False, description="The user asks to reword the WHOLE parts the edit ops name "
                          "(shorten, rephrase, tone); one piece of a part: fragment.")
    every_part: bool = Field(default=False, description="The change is for the whole thread, no part named.")
    model: str = ""
    model_once: bool = Field(default=False, description=MODEL_ONCE)
    from_source: bool = Field(default=False, description="It adds facts from the chat's link or video.")
    char_limit: Optional[int] = Field(default=None, description="Most characters per part the user named.")
    networks: list[str] = Field(default_factory=list, description="Networks the user names for a new thread; "
                                "the post also on others: schedule set_accounts only these first.")


class Setting(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str = Field(description="The setting's key as \"Network settings\" lists it for that network "
                     "(community_id, reply_settings, privacy_status, ...).")
    value: str = Field(description="JSON: true, 3, \"following\", \"https://x.com/i/communities/123\"; a video's "
                       "cover (thumbnail_media_id): a library file_id or the post's own media_id from get_post_setup "
                       "as a JSON string; a Pinterest board/Discord channel: its id, or name on a post made here; "
                       "null clears.")
    photo: int = Field(default=0, description="A video's cover from a chat photo: its number (value then empty).")
    shortened: bool = Field(default=False, description="value is the user's own title cut to the network's limit.")
    network: str = ""
    accounts: list[str] = Field(default_factory=list, description="Account ids, only when the user named "
                                "accounts.")


class ScheduleAction(_Action):
    """The calendar of posts: their time, accounts and network settings."""

    kind: Literal["schedule"]
    op: Literal["schedule", "next_slot", "move", "cancel", "set_accounts", "set_settings", "use_shared_text",
                "fix_issues", "retry", "duplicate"] = Field(
        description="next_slot: the next free slot; move: a scheduled post to a new time; cancel: unschedule (it "
        "stays a draft) or stop one going out; set_accounts: which accounts that post goes to; set_settings: its network settings; "
        "use_shared_text: the named accounts drop their own text; fix_issues: what get_post_setup's issues name (\"fix the "
        "X issue\": networks x); "
        "retry: a post again where it failed (at, else now); duplicate: a copy as a new board post (accounts: "
        "the copy's; at: schedules it).")
    targets: list[Ref] = Field(min_length=1)
    at: str = Field(default="", description="schedule/move/retry/duplicate: local 'YYYY-MM-DDTHH:MM'.")
    day_only: bool = Field(default=False, description=DAY_ONLY)
    at_zone: str = Field(default="", description=AT_ZONE)
    from_day: str = Field(default="", description="next_slot: first day allowed, 'YYYY-MM-DD'.")
    until_day: str = Field(default="", description="next_slot: last day allowed, 'YYYY-MM-DD'.")
    accounts: list[str] = Field(default_factory=list, description="Account ids the user named.")
    accounts_mode: Literal["", "only", "add", "remove"] = Field(default="", description="set_accounts: only "
                                                                 "these, these too, or not these.")
    networks: list[str] = Field(default_factory=list, description="Networks the user named, when not accounts.")
    split: bool = Field(default=False, description="fix_issues: they ask the over-limit text split into parts (only "
                        "the named accounts' version); false: shortened.")
    settings: list[Setting] = Field(default_factory=list)


class AccountsAction(_Action):
    """The chat's "Write for" accounts (where NEW posts go)."""

    kind: Literal["accounts"]
    mode: Literal["add", "remove", "only"] = Field(description="add: these too; remove: not these; only: these "
                                                   "instead.")
    accounts: list[str] = Field(default_factory=list, description="Account ids the user named by @handle.")
    networks: list[str] = Field(default_factory=list, description="Networks the user named, when not accounts.")


class PublishAction(_Action):
    """Publish now, at once; one per post."""

    kind: Literal["publish"]
    target: Ref
    accounts: list[str] = Field(default_factory=list)


#: ``manage``'s description in two: its ops on posts, every call's; its settings ops, with their fields, only in a chat
#: that loaded them (``rare_kinds``).
MANAGE_POSTS = (
    "save_draft: into their drafts; archive: on a card they confirm; restore: an archived post (cal: ref) back; "
    "open: a calendar post (cal: ref) onto the board as it is; undo: the chat's last change, with targets those "
    "posts' last change; delete_forever: only the user deletes forever, in their Archive: the code answers with "
    "the link, your message does not say it (no targets). set_default_model: the model their texts, images or videos "
    "are made with from now on, when they switch it and ask for nothing to make (model_kind, model).")
_MANAGE_SETTINGS = (
    " Their own settings: set_instructions: a section's WHOLE text after the change; set_voice: writing in their "
    "style on an account; save_skill (new or changed, its cover too); delete_skill; save_element (new or changed), "
    "delete_element; set_default_account: the account AI apps and the API use (account: its id, \"none\" clears "
    "it); disconnect: only the user disconnects an account: the code answers with the link.")


class ManageAction(_Action):
    """A post kept, archived, opened or undone, or the user's own settings changed."""

    model_config = ConfigDict(extra="ignore", json_schema_extra={"description": MANAGE_POSTS + _MANAGE_SETTINGS})

    kind: Literal["manage"]
    op: Literal["save_draft", "archive", "restore", "open", "undo", "delete_forever", "set_instructions",
                "set_voice", "save_skill", "delete_skill", "save_element", "delete_element",
                "set_default_account", "set_default_model", "disconnect"]
    targets: list[Ref] = Field(default_factory=list)
    model_kind: Literal["", "text", "image", "video"] = ""
    model: str = Field(default="", description="set_default_model: a model of that kind; \"default\": Postory's own.")
    section: Literal["", "writer", "assistant", "account", "bio", "writing_profile", "posting_language"] = Field(
        default="", description="set_instructions: writer (how posts are written), assistant (how you answer), "
        "account (one account's own instructions); one account's bio, writing_profile or posting_language "
        "(get_my_settings part account).")
    text: str = Field(default="", description="set_instructions: the section's whole text after the change; "
                      "posting_language: a language name; bio, writing_profile, posting_language: \"\" gives it "
                      "back to what Postory reads from the posts.")
    account: str = Field(default="", description="The account's id; empty: the chat's account (an account's "
                         "section, set_voice). set_default_account: the account's id, or \"none\" to clear it.")
    voice_on: Optional[bool] = Field(default=None, description="set_voice: on or off.")
    skill: str = Field(default="", description="save_skill of an existing skill, delete_skill: its slug.")
    skill_name: str = ""
    skill_description: str = Field(default="", description="save_skill: one line on what the skill does.")
    skill_instructions: str = Field(default="", description="save_skill, new: its whole instructions.")
    skill_change: str = Field(default="", description="save_skill, existing: what to change in its instructions.")
    skill_cover: Optional[int] = Field(default=None, description="save_skill: the chat photo number that is its cover; 0: none.")
    skill_on: Optional[bool] = Field(default=None, description="save_skill: turn it on or off; null keeps it.")
    skill_auto: Optional[bool] = Field(default=None, description="save_skill: false: used only when called by /name; "
                                       "true: also by itself; null keeps it.")
    skill_always: Optional[bool] = Field(default=None, description="save_skill: true applies it to all work of its "
                                         "kind, false: chosen by its description; null keeps it.")
    new_slug: str = Field(default="", description="save_skill, save_element: the /command or @name they ask for.")
    element: str = Field(default="", description="save_element of an existing item, delete_element: its slug.")
    element_name: str = Field(default="", description="Two or three words of what it shows, not its category.")
    element_category: Optional[Literal["character", "prop", "location", "brand", "voice", "other"]] = Field(
        default=None, description="save_element: what it is (get_my_settings part elements); a new one with "
        "photos needs it; null keeps it.")
    element_text: Optional[str] = Field(default=None, description="Its whole text after the change; a "
                                        "picture's: what it shows (look_at_photo), not its prompt; a "
                                        "background's: \"soft gradient background\" and its colours.")
    element_photos: Optional[list[int]] = Field(default=None, description="Its images: chat photo numbers; []: none.")
    element_keep_images: bool = Field(default=False, description="Adds element_photos to the images it has.")
    element_voice: Optional[str] = Field(default=None, description="A character's own voice, its slug; \"\" "
                                         "unlinks; null keeps.")
    element_places: Optional[list[str]] = Field(default=None, description="A character's places, slugs: the whole "
                                                "list after; null keeps.")
    element_props: Optional[list[str]] = Field(default=None, description="A character's props, likewise.")
    element_characters: Optional[list[str]] = Field(default=None, description="Whose a voice, location or prop "
                                                    "is: characters' slugs, likewise.")
    library_file: str = Field(default="", description="A voice's sample: Audio N, a library id or \"$N\".")


class ImageAction(_Action):
    """A picture drawn for a post already written, or for the chat; any redo or change of an image."""

    kind: Literal["image"]
    targets: list[Ref] = Field(default_factory=list, description="Every post their words name for it; none "
                               "named (only selected): empty, the chat.")
    redo_of: int = Field(default=0, description="The chat photo it is a new version of or replaces: a "
                         "post only selected is then no target; \"this post\" names it.")
    fresh: bool = Field(default=False, description="Another subject, or a look redone or regenerated: not made "
                        "from the image it redoes or replaces. False: a change of it (darker).")
    add: bool = Field(default=False, description="They ask for one more beside the post's images.")
    chat_only: bool = Field(default=False, description="Only when they keep it off their posts (just here, to see "
                            "first); with replace, made from that image.")
    prompt: str = Field(description="One or two sentences for the image model: the whole picture (subject, "
                        "scene, look), or with from_photos the change to make to them.")
    alt: str = Field(default="", description="One sentence saying what the picture shows.")
    aspect: Optional[Literal["1:1", "4:5", "9:16", "16:9"]] = None
    aspect_from_skill: bool = Field(default=False, description=FROM_SKILL)
    from_photos: list[int] = Field(default_factory=list, description="Chat photos it is made from: redo_of too, "
                                   "unless fresh.")
    example_photos: list[int] = Field(default_factory=list, description="Chat photos given only as a style "
                                      "example.")
    from_images: list[int] = Field(default_factory=list, description="Or the still frame_at action N of this call "
                                   "takes.")
    model: str = ""
    model_words: str = Field(default="", description=MODEL_WORDS)
    model_once: bool = Field(default=False, description=MODEL_ONCE)
    resolution: str = ""
    part: int = Field(default=0, description="A thread's part it goes on, from 1; 0: part 1.")
    replace: int = Field(default=0, description="One target, an image that is no chat photo: its place among that part's "
                         "media in get_post_setup.")
    background: bool = Field(default=False, description="A background to lay a picture on (подложка, фон): `prompt` is only "
                             "its colours, a brand's as words, and mood (\"smooth lemon yellow to black gradient\"), never a "
                             "logo, text or scene. Drawn soft, 16:9, chat only, from no photo.")

    @model_validator(mode="before")
    @classmethod
    def _one_target(cls, data: Any) -> Any:
        """A bare ``target`` is the one post named."""
        if isinstance(data, dict) and "target" in data:
            one = data["target"]
            rest = {k: v for k, v in data.items() if k != "target"}
            data = {**rest, "targets": data.get("targets") or ([one] if str(one or "").strip() else [])}
        return data

    @model_validator(mode="after")
    def _kept_off_posts(self) -> "ImageAction":
        """chat_only beats the targets; only a replace still reads one, for the image the new one is made from."""
        self.targets = [t for t in dict.fromkeys(self.targets) if str(t).strip()]
        if self.background:  # ready-made's look: words only, 16:9, no logo or photo drawn into it, never post media
            words = self.prompt.strip()
            if not words.startswith(_AS_BACKGROUND.split("{words}")[0]):
                self.prompt = _AS_BACKGROUND.format(words=words.rstrip("."))
            self.chat_only, self.replace, self.fresh, self.aspect = True, 0, True, "16:9"
            self.from_photos, self.example_photos, self.from_images = [], [], []
        if self.chat_only and not self.replace:
            self.targets, self.part = [], 0
        return self

    @field_validator("resolution", mode="before")
    @classmethod
    def _resolution(cls, v: object) -> str:
        return _tier(v)

    @field_validator("aspect", mode="before")
    @classmethod
    def _aspect(cls, v: object) -> Optional[str]:
        return v if v in ("1:1", "4:5", "9:16", "16:9") else None


#: ``VideoAction.model``'s names, the upscalers and the changers: read from the video cards (``videos/catalog``).
from app.services.videos.catalog import registry as _video_registry  # noqa: E402

_VIDEO_NAMES = tuple(_video_registry.chat_keys())
_UPSCALER_KEYS = Literal.__getitem__(("", "auto", *_video_registry.UPSCALERS))
_CHANGER_KEYS = Literal.__getitem__(("", "auto", *_video_registry.CHANGERS))


class EditPart(BaseModel):
    # One part of an edited video: Video N whole, or its seconds start..end (no docstring: it is served in the schema).
    model_config = ConfigDict(extra="ignore")
    video: VideoNumber
    start: Optional[float] = None
    end: Optional[float] = None


class VideoAction(_Action):
    """An AI video they ask for, chat photos its frames. Its own line says if it started, waits or
    was refused: never say it is being made. Video N: its number ("2"), a library video's file_id, or
    "$N": what save_file action N saves."""

    kind: Literal["video"]
    prompt: str = Field(default="", description="What happens; empty with a photo alone.")
    prompt_as_is: bool = Field(default=False, description="prompt is the finished prompt you wrote for the video "
                               "model by the video-director skill (in English, lines kept, @name for an element): "
                               "sent word for word.")
    model: str = Field(default="", description="Only one named: " + ", ".join(_VIDEO_NAMES) + ".")
    model_words: str = Field(default="", description=MODEL_WORDS)
    model_once: bool = Field(default=False, description=MODEL_ONCE)
    aspect: Optional[Literal["9:16", "1:1", "16:9"]] = None
    aspect_from_skill: bool = Field(default=False, description=FROM_SKILL)
    seconds: int = 0
    resolution: str = ""
    resolution_words: str = ""  # Theirs, when it is not the pill's (``named_settings.check_video_settings``).
    sound: Optional[bool] = None
    check_first: bool = Field(default=False, description="They ask to see it first: offered, not made.")
    start_now: bool = Field(default=False, description="They asked to skip confirming: made at once.")
    part: int = Field(default=0, ge=0, description="A video in parts: part N of `of`, `series` its title.")
    of: int = 0
    series: str = ""
    next_step: str = Field(default="", description="Under its card, in their language: what comes after.")
    start_photo: int = Field(default=0, description="0: this message's first photo.")
    end_photo: int = Field(default=0, description="Only when asked to end on it.")
    start_image: int = Field(default=0, description="Or what image or frame_at action N of this call makes.")
    end_image: int = Field(default=0, description="Its end the same way.")
    reference_photos: list[int] = Field(default_factory=list, description="Photos of what is in it (a logo), not frames.")
    reference_images: list[int] = Field(default_factory=list, description="Or what image or frame_at actions N make.")
    reference_videos: list[VideoNumber] = Field(
        default_factory=list, description="Video N clips it copies or follows (shots, motion, sound, style); "
        "not the one remade.")
    audio: list[str] = Field(default_factory=list, description="Its sound: Audio N numbers (\"7\"), "
                             "library audio ids, or \"$N\": what audio or save_file action N makes; empty: this message's audio.")
    continue_video: VideoNumber = Field(default=0, description="Video N it carries on from its end (next part, same "
                                "model); prompt: only what happens next. No frames.")
    from_video: VideoNumber = Field(default=0, description="Video N to remake or change; prompt: its words, changed.")
    edit_parts: list[EditPart] = Field(default_factory=list, description="Join, trim, cut or replace videos (free): the "
                                       "new one's parts in order, seconds. Only audio goes beside, laid over it.")
    audio_mode: Literal["", "replace", "under", "over"] = Field(
        default="", description="edit_parts' audio: under (music under their sound), over (a voice-over).")
    audio_at: float = Field(default=0, ge=0, description="edit_parts' audio starts at this second.")
    audio_from: float = Field(default=0, ge=0, description="From this second of the audio.")
    audio_to: Optional[float] = Field(default=None, gt=0, description="To this second of it.")
    audio_loop: Optional[bool] = Field(default=None, description="Repeated to the video's end: true for music, unless "
                                       "they say once; a voice false. Always said on replace.")
    audio_fade: Optional[float] = Field(default=None, ge=0, le=30, description="Seconds it fades out at its end; "
                                        "empty: music 2, a voice 0.")
    upscale: _UPSCALER_KEYS = Field(  # type: ignore[valid-type]
        default="", description="from_video recreated in 1080p: auto, unless the words name an upscaler; nothing else set.")
    change: _CHANGER_KEYS = Field(  # type: ignore[valid-type]
        default="", description="from_video changed inside, its looks only: prompt says what; reference_photos "
        "a person or thing put in. auto unless named.")
    frame_at: Optional[float] = Field(default=None, description="from_video's still at this second as a chat photo "
                                      "(free); beside it only keep_frame.")
    keep_frame: bool = Field(default=False, description="Only when they ask for that still in Media too.")
    target: Ref = Field(default="", description="The board post; empty: the chat.")
    replace: bool = Field(default=False, description="In place of the target post's video.")

    @field_validator("audio", mode="before")
    @classmethod
    def _audio(cls, v: object) -> list[str]:
        """A chat number given as a number ("Audio 7" → 7) kept as its digits; library ids as they are."""
        items = v if isinstance(v, list) else [] if v in (None, "") else [v]
        return [str(i).strip() for i in items if not isinstance(i, bool) and isinstance(i, (int, str)) and str(i).strip()]

    @field_validator("aspect", mode="before")
    @classmethod
    def _aspect(cls, v: object) -> Optional[str]:
        return v if v in ("9:16", "1:1", "16:9") else None

    @field_validator("resolution", mode="before")
    @classmethod
    def _resolution(cls, v: object) -> str:
        """"480P", " 720p " as the catalogue names them; '' for none."""
        return str(v or "").strip().lower()


class AudioPart(BaseModel):
    # One part of an edited audio: the whole of it, or its seconds start..end (no docstring: it is served in the schema).
    model_config = ConfigDict(extra="ignore")
    audio: str = Field(description="Audio N's number (\"7\"), a library audio id, or \"$N\": the file audio or library "
                       "save_file action N of this call makes.")
    start: Optional[float] = None
    end: Optional[float] = None

    @field_validator("audio", mode="before")
    @classmethod
    def _ref(cls, v: object) -> str:
        return "" if v is None or isinstance(v, bool) else str(v).strip()


class AudioAction(_Action):
    """Their audio edited into a new MP3: a new Audio N, in Media too (free; the original stays). parts in order, in
    seconds: keep 10-20 s [{start:10,end:20}]; cut 5-8 s out [{end:5},{start:8}]; join [A, B]. One whole part with
    length, a fade or nothing else (M4A made MP3) is an edit too; a whole library MP3 alone gets its Audio N here. Its
    own line says the number."""

    kind: Literal["audio"]
    parts: list[AudioPart]
    length: Optional[float] = Field(default=None, gt=0, le=600, description="The result's seconds: repeated up to it, or "
                                    "cut there (\"make 30 s of it\").")
    fade_in: float = Field(default=0, ge=0, le=30)
    fade_out: float = Field(default=0, ge=0, le=30, description="Seconds of it at the end.")


class BackdropAction(_Action):
    """A picture put as it is on a background: margins around it, rounded corners, a shadow (free, at once, no AI:
    never `image` for this). Each result is a new Photo N, in Media too; the original stays. A picture already on a
    background: send only what changes; background "none" takes it off. Its own line says what was done."""

    kind: Literal["backdrop"]
    photos: list[int] = Field(default_factory=list, max_length=10, description="Chat photo numbers.")
    from_images: list[int] = Field(default_factory=list, description="Or the pictures image or frame_at actions N of "
                                   "this call make.")
    target: Ref = Field(default="", description="A post: its picture is replaced by the one on the background, or a "
                        "chat photo not on it yet joins it so. Empty: the chat only.")
    media: list[str] = Field(default_factory=list, max_length=10, description="target: only these pictures of it, by "
                             "media id from get_post_setup; empty with no photos: every picture on it.")
    part: int = Field(default=0, description="A thread's part a joining photo goes on, from 1; 0: part 1.")
    background: str = Field(default="", description="An Elements @slug (their brand backgrounds are there), a library "
                            "image's id, or `preset:` and " + ", ".join(_BACKDROPS) + ".")
    background_photo: int = Field(default=0, description="Or a chat photo as the background.")
    background_image: int = Field(default=0, description="Or the background image action N of this call draws "
                                  "(its background true).")
    shape: Optional[Literal["auto", "background", "1:1", "4:5", "16:9", "9:16"]] = Field(
        default=None, description="auto (as made): even margins around the picture; background: the background's own shape.")
    padding: Optional[int] = Field(default=None, ge=0, le=30, description="Margin, % of the short side; as made 8.")
    corners: Optional[int] = Field(default=None, ge=0, le=50, description="Rounding, % of the short side; as made 4.")
    shadow: Optional[Literal["none", "soft", "strong"]] = None


class MediaAction(_Action):
    """A post's media beyond the chat's photos: attach_url puts the image, video or audio at a link the user sent onto
    ONE board post; save_to_library saves a board post's media (ids from get_post_setup) to their library;
    use_version, nothing drawn, puts a chat photo they choose ("put photo 1 back"; never a redo) in place of its
    other versions (targets: if named, not the selected one; empty: every post)."""

    kind: Literal["media"]
    op: Literal["attach_url", "save_to_library", "use_version"]
    target: Ref = ""
    targets: list[Ref] = Field(default_factory=list)
    photo: int = 0
    url: str = Field(default="", description="attach_url: the link to the file itself, as the user sent it, or "
                     "a connector result's ref (1a2b3c4d:2).")
    alt: str = Field(default="", description=f"attach_url: alt text, {QUOTE}.")
    part: int = Field(default=0, description="attach_url: a thread's part it goes on, from 1; 0: part 1.")
    media: list[str] = Field(default_factory=list, description="save_to_library: the post's media ids; empty: all.")


class LibraryAction(_Action):
    """Their media library (ids from get_my_settings part "media"; "root": General). save_folder: new (name,
    parent) or renamed; delete_folder: with its subfolders, files to General; update_files: moved (folder),
    placed before/after a file, kept, or one file's alt_text or new name; settings: the default
    folder, a period longer or never (0); save_photos: chat photos in, no post (folder; empty: where new files land);
    save_file: a connector's files by their refs; delete_files: deleting files or a shorter period is the
    user's own: the code answers with the link."""

    kind: Literal["library"]
    op: Literal["save_folder", "delete_folder", "update_files", "settings", "save_photos", "save_file", "delete_files"]
    folder: str = Field(default="", description="A folder id: renamed, deleted, or where files go.")
    name: str = Field(default="", description="save_file: a name that says what the file is (the title it was "
                      "made under); a name the service gave the file stays.")
    parent: str = Field(default="", description="save_folder: the folder it goes in; empty: top level.")
    files: list[str] = Field(default_factory=list, description="update_files: file ids; save_file: refs "
                             "(1a2b3c4d:2).")
    before: str = Field(default="", description="A file id to place them before.")
    after: str = Field(default="", description="A file id to place them after.")
    keep_in_library: Optional[bool] = None
    alt_text: Optional[str] = Field(default=None, description=f"update_files, one file: its alt text, {QUOTE}; "
                                    "\"\" clears it.")
    default_folder: str = Field(default="", description="settings: the folder id new files land in.")
    drafts_days: Optional[int] = Field(default=None, description="Days before files on drafts are deleted: 7, "
                                       "30, 90 or 0 (never).")
    published_days: Optional[int] = Field(default=None, description="The same for files no post holds.")
    library_days: Optional[int] = Field(default=None, description="The same for library files: 30, 90, 180, "
                                        "365 or 0.")
    photos: list[int] = Field(default_factory=list, description="save_photos: chat photo numbers.")


class DataAction(_Action):
    """Account data (X, Threads, Bluesky): refresh fetches an account's latest posts and numbers, rebuild_profile
    writes its writing profile again (both priced first, then run with confirmed_price); cancel_refresh stops a
    running refresh; auto_update answers an ask to turn automatic updates on or off."""

    kind: Literal["data"]
    op: Literal["refresh", "rebuild_profile", "cancel_refresh", "auto_update"]
    account: str = Field(default="", description="The account's id; empty: the chat's account.")
    confirmed_price: Optional[float] = Field(
        default=None, description="The credits your last reply told, only on the user's yes to that price.")
    run_id: str = Field(default="", description="cancel_refresh: the run's id from get_account_data.")


class FeedAction(_Action):
    """An RSS feed (ids: get_my_settings part feeds): create follows url, each new article a draft at a post and
    link's credits; update sends only what changes; check reads it now; delete unfollows (drafts stay)."""

    kind: Literal["feed"]
    op: Literal["create", "update", "check", "delete"]
    feed: str = Field(default="", description="The feed's id.")
    url: str = Field(default="", description="create: the link the user sent.")
    accounts: list[str] = Field(default_factory=list, description="Account ids for its drafts; create, empty: "
                                "the chat's account.")
    mode: Literal["", "draft", "queue", "auto_publish"] = Field(
        default="", description="draft (default); queue: a draft in the next free slot; auto_publish: published, "
        "only when they ask it to publish by itself.")
    name: str = Field(default="", description="update: its new name.")
    on: Optional[bool] = Field(default=None, description="update: on or off.")


class LabelAction(_Action):
    """A post label (part labels): save makes one (name) or renames or recolours the one named; delete takes it off
    every post (the posts stay)."""

    kind: Literal["label"]
    op: Literal["save", "delete"]
    label: str = Field(default="", description="Its id or name; save, empty: a new one.")
    name: str = Field(default="", description="save: its name or new name.")
    color: Literal["", "gray", "black", "lime", "teal", "green", "amber", "red", "purple", "dark green",
                   "gray-green", "brick"] = ""


class SetSetting(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str
    value: str = Field(description="As set_settings takes it (JSON; null clears it).")
    network: str = ""
    accounts: list[str] = Field(default_factory=list)


class SetAction(_Action):
    """A saved Set (part sets). save, no post needed: a new one (name, accounts), or the one in set changed: only
    what you send changes (name renames it). Or save a board post's accounts and setup as it is: target and name
    alone. delete: the Set (its posts stay)."""

    kind: Literal["set"]
    op: Literal["save", "delete"]
    target: Ref = ""
    set: str = Field(default="", description="The Set to change or delete.")
    name: str = ""
    accounts: list[str] = Field(default_factory=list, description="Account ids, the first its main one.")
    accounts_mode: Literal["only", "add", "remove"] = Field(default="only", description="A change: these instead, "
                                                             "these too, or not these.")
    settings: list[SetSetting] = Field(default_factory=list, description="Its accounts' network settings.")
    parts: Optional[list[str]] = Field(default=None, description="Its starter text, a string a part; [] clears.")
    first_comment: Optional[str] = Field(default=None, description="\"\" clears it.")
    first_comment_delay_seconds: Optional[int] = Field(default=None, description="Its wait: 0, or 60–7200.")
    labels: Optional[list[str]] = Field(default=None, description="All its label names; [] clears.")
    replace: bool = Field(default=False, description="true only on their word to replace the Set of this name; "
                          "else code asks.")


class NotificationsAction(_Action):
    """Their Postory emails and Telegram alerts (part notifications); only what you send changes."""

    kind: Literal["notifications"]
    setup_guidance_emails: Optional[bool] = None
    problem_alert_emails: Optional[bool] = None
    news_emails: Optional[bool] = None
    telegram_alerts: Optional[bool] = None


class RenewalAction(_Action):
    """Cancel (on false) or resume a renewal (part renewals): plan; storage, paid space."""

    kind: Literal["renewal"]
    renewal: Literal["plan", "storage"]
    on: bool


class ChoiceAction(_Action):
    """A new choice of an account's own setting (a new board), made on its network only when the user asks;
    one of that name already there is used, none made. A post onto it in the same call: a later schedule
    set_settings, value "$N" (N: this action's place)."""

    kind: Literal["choice"]
    account: str = Field(default="", description="The account's id; empty: the one account that takes it.")
    key: str = Field(description="The setting's key, as get_post_setup's can_make lists it.")
    name: str = Field(description=f"Its name, {QUOTE}.")


class ShareAction(_Action):
    """No-login links. A saved post's: preview (read-only); review: for a client's approval (asked again, unchanged:
    the same link); revoke_preview, revoke_review; review_status: its status and the client's comments, shown by
    the code. This whole chat's (no target): chat: public, revoke_chat: private, chat_status."""

    kind: Literal["share"]
    op: Literal["preview", "revoke_preview", "review", "revoke_review", "review_status", "chat", "revoke_chat",
                "chat_status"]
    target: Ref = ""
    quote: str = Field(default="", description="chat, revoke_chat: their words asking it, copied exactly from this "
                       "message.")

    @property
    def of_chat(self) -> bool:
        """It is about the chat itself, not a post."""
        return self.op in ("chat", "revoke_chat", "chat_status")


class PublishedAction(_Action):
    """A post that went out: comment: the user's own comment added under the live post (a link, a first comment
    asked after it was published), now or later; stop: its waiting comment, thread parts or upload never go
    out; edit: part 1's text on its network, at once; delete: only the user deletes it there, the code answers with
    its link."""

    kind: Literal["published"]
    op: Literal["comment", "stop", "edit", "delete"]
    target: Ref
    text: str = Field(default="", description="comment: its whole text; edit: part 1's whole new text.")
    delay_minutes: int = Field(default=0, description="comment: minutes from now until it goes out, 0 (at once) "
                               "to 120.")
    accounts: list[str] = Field(default_factory=list, description="comment, stop: account ids, only if the user "
                                "named some.")
    their_words: bool = Field(default=False, description="text is the user's own words, copied exactly.")
    account: str = Field(default="", description="edit: the account's id, when it went out on several.")


WeekDays = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun", "weekdays", "weekend", "every_day"]


class SlotAsk(BaseModel):
    model_config = ConfigDict(extra="ignore")
    days: WeekDays
    time: str = Field(description="'HH:MM', 24-hour, the account's time zone.")


class PostingTimesAction(_Action):
    """One account's weekly posting times (the times "next free slot" and the queue use), their on/off switch,
    and its finisher (a closing part sent after every thread). Only what you send changes; read
    get_my_settings part posting_times first."""

    kind: Literal["posting_times"]
    account: str = Field(default="", description="The account's id; empty: the chat's account.")
    add: list[SlotAsk] = Field(default_factory=list, description="Times to add.")
    remove: list[SlotAsk] = Field(default_factory=list, description="Times to take off.")
    clear: bool = Field(default=False, description="Take every time off first (add then gives the new list).")
    defaults: bool = Field(default=False, description="Back to Postory's default times.")
    on: Optional[bool] = Field(default=None, description="The posting times on or off.")
    finisher_text: Optional[str] = Field(default=None, description="The finisher's whole text; \"\" clears it.")
    finisher_on: Optional[bool] = None
    finisher_delay_minutes: Optional[int] = Field(default=None, description="Minutes after the thread, 1-120; 0: "
                                                  "straight after.")
    finisher_min_parts: Optional[int] = Field(default=None, description="Threads of at least this many parts.")


class RepeatAction(_Action):
    """A scheduled post repeated (a new copy each time, on the same accounts), or its repeat stopped."""

    kind: Literal["repeat"]
    target: Ref
    every: Literal["day", "3_days", "week", "2_weeks", "month", "stop"] = Field(
        description="How often, from its scheduled time; stop: no more copies (the ones made stay).")
    until: str = Field(default="", description="The last day a copy may fall, 'YYYY-MM-DD'; empty: no end.")


class AutoPlugAction(_Action):
    """A post's Auto-plug: once it gets min_likes likes within within_hours of going out, Postory replies under
    it with reply and/or reposts it, once. Only what you send changes."""

    kind: Literal["auto_plug"]
    target: Ref
    min_likes: Optional[int] = Field(default=None, description="Likes that set it off; 0 removes the Auto-plug.")
    within_hours: Optional[Literal[1, 6, 12, 24, 72, 168]] = None
    reply: Optional[str] = Field(default=None, description="The reply's whole text; \"\" none.")
    repost: Optional[bool] = None

    @field_validator("within_hours", mode="before")
    @classmethod
    def _hours(cls, v: object) -> Optional[int]:
        try:
            return int(v) if v is not None and int(v) in (1, 6, 12, 24, 72, 168) else None  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None


class SupportAction(_Action):
    """To the Postory team, on the user's ask only: a bug, a feature request, support (a question, payment or
    account problem) or feedback."""

    kind: Literal["support"]
    op: Literal["bug", "feature", "support", "feedback"]
    message: str = Field(description="For the team: what happened and was expected, or what they want; their details.")


_ACTIONS = tuple(
    action for action in (
          CreateAction, EditAction, ThreadAction, ScheduleAction, AccountsAction, PublishAction, ManageAction,
          ImageAction, VideoAction, MediaAction, DataAction, PostingTimesAction, RepeatAction, AutoPlugAction,
          ChoiceAction, LibraryAction, ShareAction, PublishedAction, FeedAction, LabelAction, SetAction,
          NotificationsAction, RenewalAction, SupportAction, AudioAction, BackdropAction)
    if action.model_fields["kind"].annotation.__args__[0] not in NOT_OFFERED
)
Action = Annotated[Union[_ACTIONS], Field(discriminator="kind")]
ACTION_KINDS = tuple(kind for kind in ("create", "edit", "thread", "schedule", "accounts", "publish", "manage", "image", "video", "media",
                "data", "posting_times", "repeat", "auto_plug", "choice", "library", "share", "published", "feed",
                "label", "set", "notifications", "renewal", "support", "audio", "backdrop") if kind not in NOT_OFFERED)


def with_kinds(actions: Any) -> Any:
    """A raw batch, an action with a ``brief`` (no other kind's field) and no ``kind`` said to be the create it is:
    refused, it cost a model call and one of the turn's two refused rounds."""
    if not isinstance(actions, list):
        return actions
    return [{**a, "kind": "create"} if isinstance(a, dict) and a.get("brief") and not a.get("kind") else a for a in actions]


#: What an action whose ``kind`` is missing or unknown is refused with.
NO_KIND_HINT = f"Give this action its `kind`, one of: {', '.join(ACTION_KINDS)}."


class Batch(BaseModel):
    model_config = ConfigDict(extra="ignore")
    actions: list[Action] = Field(min_length=1, max_length=MAX_ACTIONS)


class KeptBatch(BaseModel):
    """An accepted batch as the executor reads it: no cap, for one the user's click approves may hold more than a call
    does (a schedule op for each of ten new posts, ``click_gate.placing_actions``)."""

    model_config = ConfigDict(extra="ignore")
    actions: list[Action] = Field(min_length=1)


def batch_schema() -> dict:
    """``actions``' JSON schema, every kind whole (a chat gets its rare ones on demand: ``rare_kinds``), in the plain subset every route takes: refs
    inlined, a kind's ``const`` as a one-value ``enum``, ``oneOf`` as ``anyOf``, an optional field as
    its type alone (null is never needed: leave it out), titles and defaults dropped (shorter)."""
    raw = Batch.model_json_schema()
    defs = raw.pop("$defs", {})

    def inline(node):
        if isinstance(node, list):
            return [inline(v) for v in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return inline({**defs[node["$ref"].split("/")[-1]], **{k: v for k, v in node.items() if k != "$ref"}})
        options = node.get("anyOf")
        if options and any(o.get("type") == "null" for o in options):
            rest = [o for o in options if o.get("type") != "null"]
            if len(rest) == 1:
                extra = {k: v for k, v in node.items() if k not in ("anyOf", "default")}
                return inline({**rest[0], **extra})
        out = {}
        for key, value in node.items():
            if key in ("title", "discriminator", "default"):
                continue
            if key == "const":
                out["enum"] = [value]
            elif key == "oneOf":
                out["anyOf"] = inline(value)
            else:
                out[key] = inline(value)
        return out

    return inline(raw["properties"]["actions"])


__all__ = ["ACTION_KINDS", "Action", "AudioAction", "AutoPlugAction", "BackdropAction", "Batch", "ChoiceAction", "CreateAction", "DataAction", "FeedAction", "KeptBatch", "LabelAction", "SetAction", "LibraryAction",
           "MANAGE_POSTS", "MAX_ACTIONS",
           "MediaAction", "MAX_MESSAGE_CHARS", "MAX_POSTS", "NotificationsAction", "PostingTimesAction", "PublishedAction", "RenewalAction", "RepeatAction",
           "ShareAction", "SlotAsk", "SupportAction", "VideoAction",
           "NO_KIND_HINT", "batch_schema", "with_kinds"]
