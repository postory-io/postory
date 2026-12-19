"""What a create turn does after writing: the planner's placement,
as fields of ``PostPlan`` (a mixin, so ``schemas.py`` stays under its line cap); and
an edit turn's image ask for a post on the board, as fields of ``EditPlan``
(``EditImageFields``). The chat photos a post should carry are
numbers here too (``photos``, ``photos_add``): ``post_photos`` maps them to the
chat's live photos and copies them. The create plan's own ``image_prompt`` sits
in ``PostPlan`` right after ``media_request``: a mixin's fields come first in the
schema, so the planner wrote the prompt before it had decided on an image and left
it empty.

The placement is two facts the planner reads from the user's words — where the
posts go (``placement_where``: drafts, free slots, or a time they name) and whether
they ask to schedule them (``placement_schedule``) — and code combines them into one
kind (:attr:`PlanActionFields.placement`, :func:`placement_kind`). One label for both
(``free_slots`` vs ``schedule_free_slots``) made the fast model pick drafts for
"schedule them in my free slots" in 3 of 3 live tries.

Every field is a proposal the ``create_place`` node checks in code:
a placement counts only when ``placement_quote`` is this turn's words, a time (or
one per post, ``placement_times``) only when ``placement_at_quote``'s words are too, a first day for the slots (``placement_from``)
only when ``placement_from_quote`` is too; the pictures asked for (``image_prompt``,
``image_prompts``, ``image_each_post``) are drawn in the turn, at most 4.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, field_validator

#: The kinds ``studio_placement.place`` runs; ``dated_draft`` is a draft dated at the time named.
Placement = Literal["drafts", "free_slots", "schedule_free_slots", "schedule_at", "dated_draft"]
PLACEMENTS = ("drafts", "free_slots", "schedule_free_slots", "schedule_at", "dated_draft")
#: Where the planner says the new posts go (``placement_where``).
PlacementWhere = Literal["drafts", "free_slots", "at"]
PLACEMENT_WHERE = ("drafts", "free_slots", "at")


def placement_kind(where: Optional[str], schedule: bool) -> Optional[str]:
    """The placement kind of the planner's two facts: free slots or a named time are
    scheduled when the user asks to schedule them, else dated drafts; "drafts" is
    plain drafts; a schedule ask with no place named is ``schedule_at`` (code asks
    "which time?" unless a time was quoted). None: no placement asked for."""
    if where == "drafts":
        return "drafts"
    if where == "free_slots":
        return "schedule_free_slots" if schedule else "free_slots"
    if where == "at":
        return "schedule_at" if schedule else "dated_draft"
    return "schedule_at" if schedule else None


def _photo_numbers(v: object) -> list[int]:
    """Chat photo numbers (1-based ints); anything else is dropped."""
    if not isinstance(v, list):
        return []
    out = []
    for item in v:
        try:
            n = int(item)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if n >= 1 and n not in out:
            out.append(n)
    return out


PHOTOS_DESCRIPTION = (
    "The numbers of the chat's photos (\"photo 2\") the new posts should carry: the ones the "
    "User message means; this turn's photos when the post or caption is about them. Empty when "
    "no photo is meant."
)


#: The input photos of an image a create or edit turn draws (``image_offer_card``, ``image_draw``).
IMAGE_PHOTOS_DESCRIPTION = (
    "When media_request is 'generate' and the User message asks for the image made FROM chat photos — a base "
    "it changes and keeps the rest of ('an image based on photo 2', 'this photo but at night'): those photo "
    "numbers (this turn's photos when the user means the ones just sent). Empty otherwise — a photo only to "
    "put on the post is not an image's base, and an example to follow goes in image_example_photos."
)

#: The photos the user gives as an example of what to make, their subject not kept:
#: never put on the post, whether or not an image is drawn.
IMAGE_EXAMPLE_PHOTOS_DESCRIPTION = (
    "The chat photos the user gives as an EXAMPLE of what to make — its form, format, style or kind of humour, "
    "not its subject ('a joke like this', 'a post like this one', 'in the style of this photo', 'a meme like "
    "the one I sent', a drawn carousel 'in this style'), sent now or in an earlier message this one continues: "
    "those photo numbers, whether or not an image is drawn. An example never goes on the post: it is never in "
    "photos and never in image_photos. A drawn image or slide takes its look, layout and kind of humour, not "
    "its subject, people or words. image_photos + image_example_photos: at most 3. Empty otherwise."
)


def _prompts(v: object) -> list[str]:
    """Picture sentences, blanks dropped."""
    items = v if isinstance(v, list) else []
    return [" ".join(x.split()) for x in items if isinstance(x, str) and x.strip()]


#: The shape of a picture a create or edit turn draws: the user's words, else
#: their skills for these pictures (<user-skills>); passed to its card (``build_card``).
IMAGE_ASPECT_DESCRIPTION = (
    "With media_request 'generate': the picture's shape — '4:5' tall, '9:16' full-screen vertical (Stories, Reels, TikTok), '16:9' wide, '1:1' square — when the "
    "User message names one, else when the user's skills for these pictures (<user-skills>) set one; the "
    "User message wins over a skill. null when neither names a shape."
)


def clean_aspect(v: object) -> Optional[str]:
    """An image aspect the cards take, else None."""
    return v if v in ("1:1", "4:5", "9:16", "16:9") else None


#: A create turn's pictures, one sentence each (``create_place.image_cards``).
ImagePrompts = Annotated[list[str], BeforeValidator(_prompts)]
IMAGE_PROMPTS_DESCRIPTION = (
    "With media_request 'generate' and MORE than one picture asked for ('three different images', 'an image "
    "for each post', '2 pictures'): one sentence per picture, written like image_prompt, every one asked for "
    "even past 4 (code draws 4 and tells the user the rest were left out), each its own picture; for each "
    "post, one per post in the posts' order. Empty for one picture (image_prompt is it)."
)
IMAGE_EACH_POST_DESCRIPTION = (
    "With media_request 'generate': true ONLY when the pictures are one for each new post ('an image for "
    "each post', 'a picture for every one'); false when they are all for the one post."
)


class PlanActionFields(BaseModel):
    photos: list[int] = Field(default_factory=list, description=PHOTOS_DESCRIPTION)
    photos_one_each: bool = Field(
        default=False,
        description="True ONLY when each new post is to carry one photo ('a post for each', 'one per photo', "
        "'2 posts, one photo per post'): post i carries photo i; count is the number they name, else the "
        "number of photos. False for one post with all of them.",
    )
    placement_schedule: bool = Field(
        default=False,
        description="True ONLY when the User message asks to schedule, publish or post the new posts "
        "('schedule them', 'post it tomorrow at 9', 'publish them in my free slots', 'schedule them at my "
        "best times'); false when it asks to plan, save, draft or just put them somewhere ('put them in my "
        "free slots', 'plan them at my best times', 'put them on the calendar', 'save to drafts') or says "
        "nothing about it.",
    )
    placement_where: Optional[PlacementWhere] = Field(
        default=None,
        description="ONLY when the User message says where the new posts go: 'drafts' (save them to "
        "drafts, no date), 'free_slots' (my free slots / spread them over the week / at my best times / "
        "when my followers are most active / a week they name with no exact time: 'plan 5 posts for next "
        "week'), 'at' (a day or time they name: 'tomorrow at 9', 'on Friday'). null otherwise.",
    )
    placement_quote: str = Field(
        default="", description="The User message's words that ask for placement (where, "
        "and the schedule ask if any), copied verbatim as one unbroken span of the message ('at my best times'), "
        "never words from two places joined; empty when placement_where is null and "
        "placement_schedule false.",
    )
    placement_posts: list[int] = Field(
        default_factory=list,
        description="When the User message places only SOME of the new posts ('write 3 posts, and schedule "
        "post 1 for Thursday at 9' -> [1]; 'schedule the first two' -> [1, 2]): those posts' numbers as the "
        "user names them. Empty when the placement is for every new post.",
    )
    placement_posts_quote: str = Field(
        default="", description="With placement_posts: the User message's words naming those posts, verbatim, "
        "their numbers in digits as written ('post 1'). Empty otherwise.",
    )
    placement_at: str = Field(
        default="", description="placement_where 'at' only: the time as local 'YYYY-MM-DDTHH:MM', worked out "
        "from 'Today is' and the user's words. Empty otherwise.",
    )
    placement_times: list[str] = Field(
        default_factory=list,
        description="placement_where 'at' only, when the new posts go on DIFFERENT days or times ('one per "
        "day Monday to Friday at 9:00', 'on Monday, Wednesday and Friday at 10'): one local "
        "'YYYY-MM-DDTHH:MM' per new post, in the posts' order (placement_at is the first). Empty when "
        "they all go at one time.",
    )
    placement_at_quote: str = Field(
        default="", description="placement_where 'at' only: the user's words naming that time or those "
        "times, verbatim ('tomorrow at 9', 'one per day Monday to Friday at 9:00'). A time the user did "
        "not write is never yours: leave the times empty.",
    )
    placement_hour_quote: str = Field(
        default="", description="placement_where 'at' only: the user's words naming the HOUR ('at 9', '9am', "
        "'о 18:00', 'morning', 'ввечері', 'in 3 hours', '30 minutes from now', 'через 2 години'), verbatim; EMPTY "
        "when they named only a day ('on Friday', 'tomorrow'): code then asks the time.",
    )
    placement_from: str = Field(
        default="", description="placement_where 'drafts' or 'free_slots': the first day they may go on, "
        "as local 'YYYY-MM-DD', when the user names one ('from Dec 14', 'starting next Monday', 'not before "
        "the 3rd'; a week they name is its first day: 'for next week' -> next Monday), worked out from "
        "'Today is': a day with no year is its next one from today (in "
        "November, 'February 10' is next year's). Empty otherwise.",
    )
    placement_until: str = Field(
        default="", description="With placement_from, when the period they name ends: its last day as local "
        "'YYYY-MM-DD' ('for next week' -> that Sunday, 'the week of Dec 14' -> Dec 20, 'this month' -> its last "
        "day); its words are placement_from_quote. Empty for an open start ('from Dec 14', 'starting Monday').",
    )
    placement_from_quote: str = Field(
        default="", description="The user's words naming that first day, verbatim ('from Dec 14', 'for "
        "next week'). A day "
        "the user did not write is never yours: leave both empty.",
    )

    destination_accounts: list[str] = Field(
        default_factory=list, description="The ids, copied from ACCOUNTS, of the user's accounts the User message "
        "names for the new posts ('schedule it on Threads @anna' -> the id of their Threads @anna). Never a handle "
        "or a network name. Empty otherwise.",
    )
    destination_unknown_accounts: list[str] = Field(
        default_factory=list, description="The accounts the User message names for the new posts that ACCOUNTS "
        "does not hold (on the network named), as written ('for Threads @carol' with no such account -> "
        "['carol']): only told to the user, its words in destination_accounts_quote too. Empty otherwise.",
    )
    destination_every_account: bool = Field(
        default=False, description="True ONLY when the User message asks for every one of their accounts on "
        "destination_platform ('on both my Threads accounts', 'all my Threads accounts', "
        "'на обидва мої акаунти').",
    )
    destination_accounts_quote: str = Field(
        default="", description="The User message's words naming the accounts of destination_accounts, "
        "destination_unknown_accounts or destination_every_account, verbatim ('on Threads @anna', 'for Threads "
        "@carol', 'on both my Threads accounts'); never empty when one of those is set, empty when none is.",
    )
    destination_all_networks: bool = Field(
        default=False, description="True ONLY when the User message asks for ONE post on every one of their "
        "connected networks ('for each of my channels', 'post this on all my networks', 'для всіх моїх "
        "мереж'). False when different posts are meant for different networks.",
    )
    destination_all_networks_quote: str = Field(
        default="", description="With destination_all_networks: the User message's words asking for it, "
        "verbatim ('for each of my channels'). Empty otherwise.",
    )

    @field_validator("destination_accounts", "destination_unknown_accounts", mode="before")
    @classmethod
    def _normalize_accounts(cls, v: object) -> list[str]:
        return [x.strip() for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []

    @field_validator("destination_every_account", "destination_all_networks", mode="before")
    @classmethod
    def _normalize_every(cls, v: object) -> bool:
        return v is True or (isinstance(v, str) and v.strip().lower() == "true")

    @field_validator("photos", mode="before")
    @classmethod
    def _normalize_photos(cls, v: object) -> list[int]:
        return _photo_numbers(v)

    # ``PostPlan.image_photos`` sits after its ``image_prompt`` (schemas.py), so the
    # planner has decided on an image before it names the image's photos.
    @field_validator("image_photos", "image_example_photos", mode="before", check_fields=False)
    @classmethod
    def _normalize_image_photos(cls, v: object) -> list[int]:
        return _photo_numbers(v)

    @field_validator("placement_where", mode="before")
    @classmethod
    def _normalize_where(cls, v: object) -> Optional[str]:
        value = v.strip().lower() if isinstance(v, str) else None
        return value if value in PLACEMENT_WHERE else None

    @field_validator("placement_schedule", mode="before")
    @classmethod
    def _normalize_schedule(cls, v: object) -> bool:
        return v is True or (isinstance(v, str) and v.strip().lower() == "true")

    @property
    def placement(self) -> Optional[str]:
        """The kind code runs (:func:`placement_kind`); the model never writes it."""
        return placement_kind(self.placement_where, self.placement_schedule)

    @field_validator("placement_posts", mode="before")
    @classmethod
    def _normalize_placement_posts(cls, v: object) -> list[int]:
        items = v if isinstance(v, list) else []
        return sorted({int(x) for x in items if isinstance(x, int) and not isinstance(x, bool) and x > 0})

    @field_validator("placement_times", mode="before")
    @classmethod
    def _normalize_times(cls, v: object) -> list[str]:
        items = v if isinstance(v, list) else []
        return [x.strip() for x in items if isinstance(x, str) and x.strip()]

    @field_validator("placement_quote", "placement_posts_quote", "placement_at", "placement_at_quote", "placement_hour_quote",
                     "placement_from",
                     "placement_until", "placement_from_quote", "destination_accounts_quote", mode="before")
    @classmethod
    def _normalize_text(cls, v: object) -> str:
        if not isinstance(v, str) or v.strip().lower() in {"null", "none"}:
            return ""
        return v.strip()


class EditImageFields(BaseModel):
    """An edit turn that asks for an image for a post on the board: no text op is
    planned; ``edit_image.edit_image_offer`` queues the image, drawn in the turn (``image_draw``)."""

    media_request: Literal["none", "generate"] = Field(
        default="none",
        description="'generate' ONLY when the User message asks Postory to make an image or picture "
        "for a post on the board; 'none' otherwise, including a post ABOUT images.",
    )
    image_prompt: str = Field(
        default="", description="When media_request is 'generate': a one-sentence description of the "
        "picture itself for that post, in the 'Image prompt language'; never names a photo, post or other image. "
        "Empty otherwise.",
    )
    image_prompt_verbatim: str = Field(
        default="", description="When media_request is 'generate', ONLY when the User message asks to send its "
        "own image prompt as is ('use exactly this prompt'): that prompt copied character for character, line "
        "breaks too. Empty otherwise.",
    )
    image_quote: str = Field(
        default="", description="When media_request is 'generate': the User message's own words that ask for "
        "the image, copied verbatim as one unbroken span ('add a picture to post 2'). A skill never asks for an "
        "image: with no such words in the User message, media_request is 'none'.",
    )
    image_model: Optional[Literal["nano_banana", "gpt_image", "grok", "seedream", "flux"]] = Field(
        default=None, description="When media_request is 'generate': the image model the User message names "
        "('with Grok' -> grok, 'use GPT Image' -> gpt_image, nano_banana, seedream, flux); null when it names none.",
    )
    image_photos: list[int] = Field(default_factory=list, description=IMAGE_PHOTOS_DESCRIPTION)
    image_example_photos: list[int] = Field(default_factory=list, description=IMAGE_EXAMPLE_PHOTOS_DESCRIPTION)
    image_aspect: Optional[Literal["1:1", "4:5", "9:16", "16:9"]] = Field(default=None, description=IMAGE_ASPECT_DESCRIPTION)
    media_remove: list[int] = Field(
        default_factory=list,
        description="The numbers, from 'Media on the posts', of the media to take OFF the post the user means "
        "('remove the image from post 2', 'delete the second picture', 'take the photo off it'; every number for "
        "'remove all the images'). The post stays; nothing is drawn. Empty otherwise.",
    )
    image_replace_index: Optional[int] = Field(
        default=None,
        description="When media_request is 'generate' and the new image takes the place of one already on "
        "that post ('refresh its image', 'change the picture'): that image's number in the post's media "
        "list. null to add it beside the post's media.",
    )
    image_add: bool = Field(
        default=False,
        description="When media_request is 'generate': true ONLY when the user asks for one more picture "
        "beside the post's images ('add another image', 'one more picture'); false for a change or redo of "
        "an image — code then puts the new version in the place of the image it starts from on that post.",
    )
    image_fresh: bool = Field(
        default=False,
        description="With image_replace_index: true ONLY when the user wants a brand-new picture in that "
        "image's place, not a change of it ('replace it with a photo of a cat'); false for a change "
        "('make it darker', 'refresh it') — code then draws from the image it replaces.",
    )
    image_slide_headline: str = Field(
        default="", description="With image_replace_index on a carousel slide (an image with words drawn on it) "
        "whose words the User message changes: the new headline it draws. Empty when its words stay.",
    )
    image_slide_line: str = Field(default="", description="As image_slide_headline, for the slide's smaller line.")
    image_slide_scene: str = Field(
        default="", description="With image_replace_index on a carousel slide: whenever this change alters what the "
        "slide's picture shows (a new subject, object or place — in image_prompt too, with or without new words), "
        "the scene it shows after, in a few words (\"a glass of water on a bedside table\"); it becomes the "
        "slide's alt. Empty when the picture's subject stays (only its look or its words change).",
    )
    photos_add: list[int] = Field(
        default_factory=list,
        description="The chat photo numbers to put on a post already on the board ('add photo 2 to the "
        "second post', 'add this photo to it', 'use this one instead'). Empty otherwise.",
    )
    photos_replace: bool = Field(
        default=False,
        description="True ONLY when photos_add take the place of the photos already on that post "
        "('use this one instead', 'replace the photo with this one'); false to add beside them.",
    )
    photo_to_post: bool = Field(
        default=False,
        description="True when the User message asks to put a photo from the chat on a post already on "
        "the board — also when no photo number fits (the chat has no photos, 'add a photo to post 1'). "
        "Code answers which photo is missing; never set error for it.",
    )

    @field_validator("media_request", mode="before")
    @classmethod
    def _normalize_media_request(cls, v: object) -> str:
        return "generate" if isinstance(v, str) and v.strip().lower() == "generate" else "none"

    @field_validator("image_model", mode="before")
    @classmethod
    def _normalize_image_model(cls, v: object) -> Optional[str]:
        return v if v in ("nano_banana", "gpt_image", "grok", "seedream", "flux") else None

    @field_validator("image_quote", mode="before")
    @classmethod
    def _normalize_image_quote(cls, v: object) -> str:
        return v.strip() if isinstance(v, str) and v.strip().lower() not in {"null", "none"} else ""

    @field_validator("photos_add", "image_photos", "image_example_photos", "media_remove", mode="before")
    @classmethod
    def _normalize_photos_add(cls, v: object) -> list[int]:
        return _photo_numbers(v)

    @field_validator("image_aspect", mode="before")
    @classmethod
    def _normalize_aspect(cls, v: object) -> Optional[str]:
        return clean_aspect(v)

    @field_validator("image_replace_index", mode="before")
    @classmethod
    def _normalize_replace_index(cls, v: object) -> Optional[int]:
        numbers = _photo_numbers([v])
        return numbers[0] if numbers else None

    @field_validator("image_prompt", mode="before")
    @classmethod
    def _normalize_prompt(cls, v: object) -> str:
        if not isinstance(v, str) or v.strip().lower() in {"null", "none"}:
            return ""
        return v.strip()


__all__ = [
    "IMAGE_ASPECT_DESCRIPTION",
    "IMAGE_PHOTOS_DESCRIPTION",
    "PLACEMENTS",
    "PLACEMENT_WHERE",
    "EditImageFields",
    "Placement",
    "PlacementWhere",
    "PlanActionFields",
    "clean_aspect",
    "placement_kind",
]
