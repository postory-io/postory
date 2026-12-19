"""The manage planner's structured output (archive, restore, drafts, history).

Split out of ``schemas.py`` on the 500-line rule: only ``manage.py`` reads it.
Give a new choice "" for no answer in its enum, not null: null adds a grammar unit to each field, and
the plan sits just under the budget of one request.
"""

from typing import List, Literal, Optional, get_args

from pydantic import BaseModel, Field, field_validator

from app.agents.graph.pipeline.account_fields import EveryAccountFields
from app.agents.graph.pipeline.schemas import (
    DestinationPlatform,
    ErrorCode,
    _clean_destination,
    _NULLISH_TOKENS,
    _clean_error_value,
    _clean_position,
    _clean_quote,
)


#: The manage planner's codes: the shared ones and ``needs_account`` — only which account a save
#: goes to is missing, code's to pick or ask (``save_accounts``), never a post to pick.
ManageErrorCode = Literal[get_args(ErrorCode) + ("needs_account",)]


def _clean_manage_error_code(v: object) -> str:
    value = v.strip().casefold() if isinstance(v, str) else ""
    return value if value in get_args(ManageErrorCode) else ("other" if value and value not in _NULLISH_TOKENS else "")


ManageAction = Literal[
    "archive", "archive_all", "delete_forever", "save_to_drafts",
    "show_history", "restore_last",
    # The user's settings (``manage_settings``).
    "set_instructions", "set_voice", "save_skill", "delete_skill", "save_element", "delete_element",
]


class ManageOperation(EveryAccountFields):
    """One management op resolved by the manage planner."""

    action: ManageAction
    post_id: str = Field(
        default="",
        description="Target post id for archive / save_to_drafts(post).",
    )
    content: str = Field(
        default="",
        description="Verbatim raw text for save_to_drafts when the user supplies text (no post_id).",
    )
    position: Optional[int] = Field(
        default=None,
        description="The 1-based position the user named for this op ('the second' = 2, 'post 3' = 3, "
        "'the last' = -1), in the list `list`; null when they named the post another way.",
    )
    list: Literal["board", "archived"] = Field(
        default="board",
        description="The list `position` / `post_id` points into: 'archived' for the ARCHIVED POSTS, "
        "'board' for the active SESSION POSTS.",
    )
    earlier_version: bool = Field(
        default=False,
        description="restore_last naming a post: true when the user asks for that post's earlier TEXT ('the "
        "previous version of post 2', 'undo the edit on post 2'); false when they ask to bring a removed post "
        "back ('restore post 2', 'bring back post 2 from the archive').",
    )
    network: Optional[DestinationPlatform] = Field(
        default=None,
        description="save_to_drafts only: the network whose account the user names for the draft "
        "('as a draft for my Bluesky account', 'save it to X', 'в чернетки для Threads'); null when "
        "they name none.",
    )
    network_quote: str = Field(
        default="",
        description="The user's words naming `network`, copied verbatim from the user message; empty "
        "when network is null.",
    )

    account: str = Field(
        default="",
        description="save_to_drafts, set_voice, set_instructions with section=account: the id of the ONE "
        "account the user picks for this op (several picked: one op each), copied from ACCOUNTS — never a "
        "handle or network name; named now ('for @me.bsky.social': that account's id) or chosen from the "
        "accounts the last assistant reply listed ('the second one' = the id of the second it listed); empty "
        "otherwise.",
    )

    any_account: bool = Field(
        default=False,
        description="save_to_drafts: true when the user asks for the draft on an account of theirs without "
        "naming which ('on one of my accounts', 'to my account', 'on any account'); accounts_quote holds "
        "those words. Code picks the account or asks which.",
    )
    accounts_quote: str = Field(
        default="",
        description="save_to_drafts with every_account or any_account: the user's words asking for every "
        "account ('for both accounts') or for one of them ('on one of my accounts'), copied verbatim from "
        "the user message; empty otherwise.",
    )

    section: Literal["", "writer", "assistant", "account"] = Field(
        default="",
        description="set_instructions (empty otherwise): writer = how every post is written; assistant = how you answer the "
        "user in chat; account = how posts for ONE account are written (account / network name it).",
    )
    new_content: str = Field(
        default="",
        description="set_instructions: the WHOLE text of that section after the change, at most 2000 "
        "characters — its current text from YOUR SETTINGS with the user's rule added, reworded or removed "
        "and every other line kept as written; empty when they drop all of it.",
    )
    voice_on: Optional[bool] = Field(
        default=None,
        description="set_voice: true to write in the user's own style on that account, false to stop.",
    )
    skill: str = Field(
        default="",
        description="save_skill of an existing skill, delete_skill: its slug, copied from SKILLS; empty for "
        "a new skill.",
    )
    skill_name: str = Field(
        default="",
        description="save_skill: a new skill's name (the user's, else a short one you choose), or the new "
        "name they ask for; empty to keep it.",
    )
    skill_description: str = Field(
        default="",
        description="save_skill: one line the user reads in their skill menu — first what the skill does, "
        "then when it applies (\"Adds a short money-mistake story. Use when a post asks for one.\"), a new "
        "skill's, or the new one they ask for; empty to keep it.",
    )
    skill_instructions: str = Field(
        default="",
        description="save_skill of a NEW skill: its whole instructions, written from what the user asks to "
        "save (a rule they gave, a post's style, the recent conversation).",
    )
    skill_change: str = Field(
        default="",
        description="save_skill of an existing skill whose instructions change: what to change in them, "
        "as the user asks it ('also ban em dashes'); empty when only its name or description changes.",
    )
    skill_cover: Optional[int] = Field(
        default=None,
        description="save_skill: the number of the chat photo (PHOTOS) that becomes the skill's cover picture; 0 "
        "takes the cover off; null keeps it. The cover alone changes nothing in its instructions.",
    )
    skill_on: Optional[bool] = Field(
        default=None, description="save_skill: true turns the skill on, false off; null keeps it.",
    )
    skill_auto: Optional[bool] = Field(
        default=None,
        description="save_skill: false makes the skill run only when the user calls it by /name; true lets Postory "
        "also use it by itself when a request fits; null keeps it.",
    )
    skill_always: Optional[bool] = Field(
        default=None,
        description="save_skill: true applies it to every piece of work of its kind, false lets it be chosen by "
        "its description; null keeps it.",
    )
    new_slug: str = Field(
        default="",
        description="save_skill, save_element: the command the user asks for (\"call it /hook\", \"make it "
        "@logo\"), without its / or @; empty to keep it (a new one's comes from its name).",
    )
    element: str = Field(
        default="",
        description="save_element of an existing item, delete_element: its slug, copied from ELEMENTS; "
        "empty for a new item.",
    )
    element_name: str = Field(
        default="",
        description="save_element: a new item's name (the user's, else a short one you choose), or the new "
        "name they ask for; empty to keep it.",
    )
    element_text: Optional[str] = Field(
        default=None,
        description="save_element: a new item's text in the user's own words, or the WHOLE text that takes "
        "an existing item's place; null to keep it (a new item of images alone has none).",
    )
    element_category: Optional[Literal["character", "prop", "location", "brand", "voice", "other"]] = Field(
        default=None,
        description="save_element: what it is — character (a person, mascot or animal kept the same in every "
        "image and video), prop (a product or object kept with its exact shape and label), location (a place or "
        "background), brand (logo, colors and look to follow), voice (how someone speaks: one audio sample), other "
        "(anything: a text, hashtags, a photo, a clip). A video only in brand or other. Required for a new item with "
        "photos; null keeps it (none: other).",
    )
    element_change: str = Field(
        default="",
        description="save_element of an existing item, element_text null: what to change in its text, as the "
        "user asks it; empty when its text stays.",
    )
    element_photos: Optional[List[int]] = Field(
        default=None,
        description="save_element: the numbers of the chat photos that are its images, in order; [] takes "
        "its images off; null keeps them.",
    )
    element_audio: str = Field(
        default="",
        description="save_element of a voice: its sample — a chat Audio N number (\"7\") or a library audio id; "
        "empty keeps it.",
    )
    element_keep_images: bool = Field(
        default=False,
        description="With element_photos on an existing item: true adds them to the images it has, false puts "
        "them in their place.",
    )
    element_voice: Optional[str] = Field(
        default=None,
        description="save_element of a character: its own voice, a voice element's slug; \"\" unlinks it; null keeps it.",
    )
    element_places: Optional[List[str]] = Field(
        default=None,
        description="save_element of a character: its places, location elements' slugs — the WHOLE list after the "
        "change; [] none; null keeps it.",
    )
    element_props: Optional[List[str]] = Field(
        default=None,
        description="save_element of a character: its props (clothes, things), prop elements' slugs — the WHOLE list "
        "after the change; [] none; null keeps it.",
    )
    element_characters: Optional[List[str]] = Field(
        default=None,
        description="save_element of a voice, a location or a prop: the characters' slugs it belongs to — the WHOLE list "
        "after the change; [] none; null keeps it.",
    )

    @field_validator("section", mode="before")
    @classmethod
    def _normalize_section(cls, v: object) -> str:
        value = v.strip().casefold() if isinstance(v, str) else ""
        return value if value in ("writer", "assistant", "account") else ""

    @field_validator("network", mode="before")
    @classmethod
    def _normalize_network(cls, v: object) -> Optional[str]:
        return _clean_destination(v)

    @field_validator("network_quote", "accounts_quote", mode="before")
    @classmethod
    def _normalize_network_quote(cls, v: object) -> str:
        return _clean_quote(v)

    @field_validator("position", mode="before")
    @classmethod
    def _normalize_position(cls, v: object) -> Optional[int]:
        return _clean_position(v)

    @field_validator("list", mode="before")
    @classmethod
    def _normalize_list(cls, v: object) -> str:
        return "archived" if isinstance(v, str) and v.strip().casefold() == "archived" else "board"




class ManagePlan(BaseModel):
    """The manage planner's structured decision."""

    operations: list[ManageOperation] = Field(default_factory=list)
    target_quote: str = Field(
        default="",
        description="With a post SELECTED: the user's words naming OTHER posts too ('both', 'all', "
        "'the second', 'пост 2'), copied verbatim from the user message; empty when they name none.",
    )
    error_code: ManageErrorCode = Field(
        default="",
        description="Why nothing (or part) could run: post_not_found, needs_selection (a POST to pick), "
        "needs_account (only which ACCOUNT a save goes to is missing), out_of_range, other; empty when "
        "everything runs.",
    )
    error: str = Field(
        default="",
        description="Set ONLY when the request can't be executed (e.g. the referenced post doesn't exist).",
    )
    elsewhere: bool = Field(
        default=False,
        description="With post_not_found: true when the user names the posts by their content, date or "
        "account ('my tea post', 'the two posts about remote work', 'tomorrow's X post') and none of them "
        "is in SESSION POSTS — code then looks through all the user's posts; false for 'delete it' or a number.",
    )
    error_action: Literal[("",) + get_args(ManageAction)] = Field(
        default="",
        description="With error_code and no operation: the action the user asked for that could not run "
        "('save it as a draft' with no post = save_to_drafts, 'delete it' = archive, 'restore' = "
        "restore_last); empty otherwise.",
    )

    @field_validator("target_quote", mode="before")
    @classmethod
    def _normalize_quotes(cls, v: object) -> str:
        return _clean_quote(v)

    @field_validator("error_code", mode="before")
    @classmethod
    def _normalize_error_code(cls, v: object) -> str:
        return _clean_manage_error_code(v)

    @field_validator("error", mode="before")
    @classmethod
    def _normalize_error(cls, v: object) -> str:
        return _clean_error_value(v)

    @field_validator("error_action", mode="before")
    @classmethod
    def _normalize_error_action(cls, v: object) -> str:
        value = v.strip().casefold() if isinstance(v, str) else ""
        return value if value in get_args(ManageAction) else ""
