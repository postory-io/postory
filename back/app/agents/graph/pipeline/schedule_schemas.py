"""The schedule planner's structured output.

The planner only reads the request into ops; code decides what runs
(``schedule_ops.py``): an op acts only on a post of the numbered calendar list or
the board, and a time only when its ``at_quote`` is in this turn's message.
"""

import builtins
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator
from pydantic.json_schema import SkipJsonSchema

from app.agents.graph.pipeline.account_fields import EveryAccountFields
from app.agents.graph.pipeline.schemas import (
    _clean_error_value,
    _clean_position,
    _clean_quote,
)

ScheduleAction = Literal[
    "save_draft", "schedule", "schedule_next_slot", "publish_now",
    "show_calendar", "show_slots", "move", "cancel", "delete",
    "retry", "duplicate", "open", "restore", "delete_forever", "show_issues", "explain_failure",
    "set_accounts", "use_shared_text", "set_settings", "fix_issues",
]


class ScheduleRange(BaseModel):
    """A date range, local dates YYYY-MM-DD (the user's TURN_CLOCK zone)."""

    from_date: str = ""
    to_date: str = ""

    @field_validator("from_date", "to_date", mode="before")
    @classmethod
    def _clean(cls, v: object) -> str:
        return _clean_quote(v)


class PostSearch(BaseModel):
    """A search for a post in neither list: code runs it over all the user's posts and
    appends what it finds to the CALENDAR list; the planner then picks by meaning. Every field narrows;
    an empty search is none."""

    connection_ids: List[str] = Field(
        default_factory=list,
        description="Account ids from ACCOUNTS the user named the post by ('on Momix', 'my Threads post'); "
        "empty = every account.",
    )
    statuses: List[Literal["draft", "scheduled", "published", "failed", "archived"]] = Field(
        default_factory=list,
        description="What the post is now, when the user said ('the published one', 'from my archive', "
        "'my draft'); empty = any.",
    )
    date_from: str = Field(default="", description="Local 'YYYY-MM-DD': the first day the post may be on.")
    date_to: str = Field(default="", description="Local 'YYYY-MM-DD': the last day the post may be on.")
    keywords: List[str] = Field(
        default_factory=list,
        description="One to three short words from the post's topic the user named ('coffee', 'launch'), as "
        "they would appear in its text; empty when they named none.",
    )

    @field_validator("statuses", mode="before")
    @classmethod
    def _normalize_statuses(cls, v: object) -> List[str]:
        allowed = ("draft", "scheduled", "published", "failed", "archived")
        if not isinstance(v, list):
            return []
        return [s for s in (str(i).strip().casefold() for i in v) if s in allowed]

    @field_validator("connection_ids", "keywords", mode="before")
    @classmethod
    def _normalize_list(cls, v: object) -> List[str]:
        if not isinstance(v, list):
            return []
        return [str(item).strip() for item in v if isinstance(item, (str, int)) and str(item).strip()]

    @field_validator("date_from", "date_to", mode="before")
    @classmethod
    def _clean(cls, v: object) -> str:
        return _clean_quote(v)

    def empty(self) -> bool:
        return not (self.connection_ids or self.statuses or self.date_from or self.date_to or self.keywords)


class SettingChange(EveryAccountFields):
    """One network setting a set_settings op changes: code checks the key against that account's
    network schema and the value through its model."""
    # checked in ``schedule_settings_ops``. PostSearch.

    key: str = Field(description="The setting's key, exactly as NETWORK SETTINGS lists it for that network.")
    value: str = Field(
        default="",
        description="The value as JSON: true / false, a number, \"following\", \"How we ship weekly\", [\"a\", \"b\"]; "
        "null clears it back to the network's default. Empty when the user gave none (a value to WRITE: "
        "generate=true; a choice only they may make and did not: code asks).",
    )
    value_quote: str = Field(
        default="",
        description="The user's words giving that value, VERBATIM ('only people I follow can reply', 'How we ship "
        "weekly', 'make it private'); empty for generate=true.",
    )
    generate: bool = Field(
        default=False,
        description="True when the user asks you to WRITE the value (a title, tags, a Threads topic: 'write a "
        "title for YouTube', 'suggest tags'): value stays empty, code writes it.",
    )
    # Chat v2's alone, never in the planner's grammar: the value is the user's title cut to the limit.
    shortened: SkipJsonSchema[bool] = False
    # typing.List: ScheduleOp below shadows the builtin; kept the same here.
    connection_ids: List[str] = Field(
        default_factory=builtins.list,
        description="Account ids from ACCOUNTS when the user names an account or handle; empty otherwise.",
    )
    network: str = Field(default="", description="The network the user names for it ('on Threads' -> 'threads'); "
                         "empty when none.")
    accounts_quote: str = Field(default="", description="The user's words picking which account(s), VERBATIM "
                                "('@anna', 'both'); empty otherwise.")

    @field_validator("key", "network", mode="before")
    @classmethod
    def _clean_key(cls, v: object) -> str:
        return _clean_quote(v).casefold() if isinstance(v, str) else ""

    @field_validator("value", mode="before")
    @classmethod
    def _keep_value(cls, v: object) -> str:
        """Any JSON value the model wrote, as its JSON text ("null" kept: it clears the setting)."""
        import json

        if v is None:
            return ""
        if isinstance(v, str):
            return v.strip()
        try:
            return json.dumps(v, ensure_ascii=False)
        except (TypeError, ValueError):
            return ""

    @field_validator("value_quote", "accounts_quote", mode="before")
    @classmethod
    def _clean(cls, v: object) -> str:
        return _clean_quote(v)

    @field_validator("connection_ids", mode="before")
    @classmethod
    def _normalize_ids(cls, v: object) -> List[str]:
        if not isinstance(v, list):
            return []
        return [str(item).strip() for item in v if isinstance(item, (str, int)) and str(item).strip()]


class ScheduleOp(EveryAccountFields):
    """One action the user asked for."""

    action: ScheduleAction
    list: Literal["board", "calendar"] = Field(
        default="board",
        description="Where the post is: 'board' for the SESSION POSTS, 'calendar' for the "
        "numbered CALENDAR list (scheduled posts and dated drafts).",
    )
    position: Optional[int] = Field(
        default=None,
        description="The 1-based number of the post in `list` ('the second' = 2, 'the last' = -1); "
        "null when the user named it another way.",
    )
    post_id: str = Field(
        default="",
        description="The post's id copied from `list` when the user named it by content; empty otherwise.",
    )
    named_by: Literal["", "number", "it", "words", "time", "account", "answer", "all", "kind"] = Field(
        default="",
        description="How the user's words name THIS post: 'number' ('post 2', 'the second'), 'it' ('it', 'that "
        "one', 'this post'), 'words' (its topic or text: 'the coffee one'), 'time' (its day or time: 'my Tuesday "
        "post'), 'account' (its account or network: 'my Threads post'), 'answer' (an answer to 'which post?'), "
        "'all' ('all my scheduled posts', 'both'), 'kind' (only what it is, or nothing: 'my scheduled post', "
        "'the post', 'my draft'). Code asks which when 'kind' fits several posts.",
    )
    ref_date: str = Field(
        default="",
        description="list='calendar' named by its day ('my Tuesday post', 'tomorrow's post'): that day as "
        "local 'YYYY-MM-DD' from TURN_CLOCK / NEXT DAYS; empty otherwise. Code asks which when that day "
        "holds several posts and ref_time is empty.",
    )
    ref_time: str = Field(
        default="",
        description="The post's own time when the user named it ('the 12:00 one', 'my Tuesday 10:00 post') "
        "as 'HH:MM'; empty otherwise (never the NEW time of a move).",
    )
    pick_quote: str = Field(
        default="",
        description="The user's words that single out ONE post — among a day's ('the last one', 'останній', "
        "'the evening one', 'the coffee one', 'the second'), or an answer to 'which post?' ('the Tuesday one', "
        "'другий, з вівторка') — verbatim; empty when they named the day alone (code then asks which). Never "
        "the words of the new time: those are at_quote.",
    )
    at_local: str = Field(
        default="",
        description="The time the user asked for as ISO local 'YYYY-MM-DDTHH:MM', worked out from "
        "TURN_CLOCK; empty when they named no time for THIS post (the operation is still emitted: code "
        "asks its time).",
    )
    at_quote: str = Field(
        default="",
        description="The user's words naming that time (for schedule_next_slot: the day it may start "
        "from), copied VERBATIM from the user message ('tomorrow at 9', 'у вівторок о 9:30', "
        "'no earlier than December 14'); empty when they named none.",
    )
    hour_quote: str = Field(
        default="",
        description="The user's words naming the HOUR of at_local — a clock time ('9am', 'at 10:00', 'о 9:30', "
        "'9' answering 'Which time?'), a part of the day ('morning', 'tonight', 'ввечері') or a distance from now "
        "('in 3 hours', '30 minutes from now', 'через 2 години') — VERBATIM, from the "
        "earlier message they are in too. EMPTY when they named only a day or date ('on friday', 'tomorrow', "
        "'Dec 4'): code then asks the time, or keeps the post's own time on that day (a move).",
    )
    at_placed: bool = Field(
        default=False,
        description="schedule 'where you placed them' / 'as planned': the post's own planned date (a dated "
        "draft) is its time; at_local and at_quote stay empty.",
    )
    # typing.List / builtins.list: the `list` field above shadows the builtin in this class body.
    connection_ids: List[str] = Field(
        default_factory=builtins.list,
        description="Account ids from ACCOUNTS when the user named accounts; empty = the post's own.",
    )
    accounts_quote: str = Field(
        default="",
        description="The user's words picking WHICH account(s) of a network, VERBATIM: a handle ('@anna'), "
        "'the second one', 'both accounts', 'all my Threads accounts'; empty when they named only a network "
        "('on Threads') — with several accounts there, code asks which.",
    )
    network: str = Field(
        default="",
        description="The network the user names for this operation ('on Threads' -> 'threads', "
        "'в X' -> 'x'); empty when they name none.",
    )
    network_quote: str = Field(
        default="",
        description="The user's words naming that network, VERBATIM ('on Threads'); empty when none.",
    )
    accounts_mode: Literal["", "only", "add", "remove", "none", "all"] = Field(
        default="",
        description="set_accounts: 'only' (the post goes to exactly the accounts named), 'add' (them too), "
        "'remove' (not to them), 'none' (to no account), 'all' (every connected account); empty otherwise.",
    )
    # Code's alone, never in the planner's grammar: the plan's next "only" ops on the same post, which this one
    # stands for too (``accounts_plan.only_together``).
    also: SkipJsonSchema[List["ScheduleOp"]] = Field(default_factory=builtins.list)
    settings: List[SettingChange] = Field(
        default_factory=builtins.list,
        description="set_settings: one entry per network setting the user asks to change on this post, in their "
        "order; empty for every other action.",
    )
    split_quote: str = Field(
        default="",
        description="fix_issues only: the user's words asking to make a too-long post a thread ('split it into a "
        "thread'), VERBATIM; empty otherwise (code shortens it).",
    )
    range: ScheduleRange = Field(
        default_factory=ScheduleRange,
        description="show_calendar / show_slots: the dates to show. schedule_next_slot: from_date = the "
        "first day it may go out ('from Dec 14', 'not before Monday', a window's first day, never before today); "
        "to_date = the last day of a window the user names ('next week' -> that Sunday, 'this week', 'in "
        "December' -> Dec 31), empty for a first day alone or none ('from Monday', 'schedule my drafts').",
    )

    @field_validator("position", mode="before")
    @classmethod
    def _normalize_position(cls, v: object) -> Optional[int]:
        return _clean_position(v)

    @field_validator("list", mode="before")
    @classmethod
    def _normalize_list(cls, v: object) -> str:
        return "calendar" if isinstance(v, str) and v.strip().casefold() == "calendar" else "board"

    @field_validator("named_by", mode="before")
    @classmethod
    def _normalize_named_by(cls, v: object) -> str:
        value = v.strip().casefold() if isinstance(v, str) else ""
        return value if value in cls.model_fields["named_by"].annotation.__args__ else ""

    @field_validator("accounts_mode", mode="before")
    @classmethod
    def _normalize_accounts_mode(cls, v: object) -> str:
        value = v.strip().casefold() if isinstance(v, str) else ""
        return value if value in ("only", "add", "remove", "none", "all") else ""

    @field_validator("post_id", "ref_date", "ref_time", "pick_quote", "at_local", "at_quote", "hour_quote", "accounts_quote",
                     "network", "network_quote", "split_quote", mode="before")
    @classmethod
    def _normalize_text(cls, v: object) -> str:
        return _clean_quote(v)

    @field_validator("connection_ids", mode="before")
    @classmethod
    def _normalize_ids(cls, v: object) -> List[str]:
        if not isinstance(v, list):
            return []
        return [str(item).strip() for item in v if isinstance(item, (str, int)) and str(item).strip()]


class SchedulePlan(BaseModel):
    """The schedule planner's decision."""

    operations: list[ScheduleOp] = Field(default_factory=list)
    find: Optional[PostSearch] = Field(
        default=None,
        description="Only when the post the user means is in NEITHER list: no operation, and the search "
        "that finds it. Code searches all their posts once and asks you again with the results.",
    )
    target_quote: str = Field(
        default="",
        description="With a post SELECTED: the user's words naming OTHER posts too, verbatim; else empty.",
    )
    # ``nothing_to_schedule`` is code's own (``schedule_which_post.schedulable``): the validator never takes it from
    # the planner.
    error_code: Literal["", "post_not_found", "needs_post", "no_drafts", "other", "nothing_to_schedule"] = Field(
        default="",
        description="Why nothing could be planned: post_not_found, needs_post (which post?), no_drafts (the user "
        "means their drafts and the CALENDAR has no UNSCHEDULED DRAFT), other.",
    )
    candidates: list[int] = Field(
        default_factory=list,
        description="With needs_post: the board numbers of the posts the words could mean "
        "('the scheduled one' with posts 1 and 3 scheduled = [1, 3]); empty otherwise.",
    )
    calendar_candidates: list[int] = Field(
        default_factory=list,
        description="With needs_post: the CALENDAR [n] of the posts a day or time could mean ('my Monday "
        "post' with three on Monday = [4, 5, 7]); empty otherwise.",
    )
    needs_post_action: Literal["", "save_draft", "schedule", "schedule_next_slot", "publish_now", "move", "cancel",
                               "delete", "retry", "duplicate", "open", "restore", "show_issues",
                               "explain_failure", "set_accounts", "use_shared_text",
                               "set_settings", "fix_issues"] = Field(
        default="",
        description="With needs_post: the action the user asked for ('restore post 2' = 'restore'); empty otherwise.",
    )
    ref_date: str = Field(
        default="",
        description="With no operation only — any needs_post, not-found, question or reason: the day the user "
        "named for the post they mean ('edit my Friday draft') as local 'YYYY-MM-DD' from TURN_CLOCK / NEXT DAYS; "
        "empty otherwise.",
    )
    connection_ids: list[str] = Field(
        default_factory=list,
        description="With no operation only: the ACCOUNTS ids of the account or network the user names for the "
        "post they mean ('edit my Friday Bluesky draft' = the Bluesky account ids); empty otherwise.",
    )
    accounts_quote: str = Field(
        default="",
        description="With connection_ids: the user's words naming that account or network, VERBATIM ('Bluesky', "
        "'on X', '@anna'); empty otherwise.",
    )
    error: str = Field(
        default="",
        description="With no operation only: one short question or reason in the user's language, shown "
        "to them. Never for a missing time (emit the operations, times left empty).",
    )

    @field_validator("connection_ids", mode="before")
    @classmethod
    def _normalize_ids(cls, v: object) -> list[str]:
        if not isinstance(v, list):
            return []
        return [str(item).strip() for item in v if isinstance(item, (str, int)) and str(item).strip()]

    @field_validator("target_quote", "ref_date", "accounts_quote", mode="before")
    @classmethod
    def _normalize_quote(cls, v: object) -> str:
        return _clean_quote(v)

    @field_validator("error_code", mode="before")
    @classmethod
    def _normalize_error_code(cls, v: object) -> str:
        value = v.strip().casefold() if isinstance(v, str) else ""
        return value if value in ("post_not_found", "needs_post", "no_drafts") else ("other" if value and value not in ("null", "none") else "")

    @field_validator("needs_post_action", mode="before")
    @classmethod
    def _normalize_needs_post_action(cls, v: object) -> str:
        value = v.strip().casefold() if isinstance(v, str) else ""
        return value if value in cls.model_fields["needs_post_action"].annotation.__args__ else ""

    @field_validator("candidates", "calendar_candidates", mode="before")
    @classmethod
    def _normalize_candidates(cls, v: object) -> list[int]:
        if not isinstance(v, list):
            return []
        return [n for n in (_clean_position(item) for item in v) if n is not None and n >= 1]

    @field_validator("error", mode="before")
    @classmethod
    def _normalize_error(cls, v: object) -> str:
        return _clean_error_value(v) or ""
