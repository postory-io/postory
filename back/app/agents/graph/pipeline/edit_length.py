"""An edit to a length the user named as a target, never a cap.

"Make post 1 about 295 characters" on a 268-character post was briefed "at most 295 ... Aim
for under 275" (``edit_briefs._limit_section``) and came back 262: the writer shrank a post the
user asked to lengthen. A number the planner marks as no ceiling (``EditPlan.char_limit_is_max``
false) is the length to reach: the brief asks for about N in the create path's band
(``post_limits.target_floor`` / ``target_ceiling``), the hard cap stays the network's or
the settings', and a result outside the band, or further from N than the post was, is fed back
once with its measured length; the second result is kept (a length miss never fails the edit).
A ceiling ("keep it under 200") is no target: it keeps the cap brief.

A length change with no number: "make post 1 a bit shorter" on 292 characters came
back 282 while the reply said "about 15%", the planner's guess, never measured. The planner now
sets ``EditOperation.relative_length`` (or ``relative_percent``: "20% shorter"); code sizes the target from the post's own length
(:func:`relative_target`), under the hard cap, and briefs and feeds it back as above in a band that
also asks for at least half the move (:func:`relative_band`: 282 sits inside 248's ±25%). It is no
user limit: never stored on the post.
"""

from typing import Optional

from app.agents.shared.networks import network_name
from app.agents.tools.post_limits import LENGTH_BY_EYE, counting_note, target_ceiling, target_floor


def length_target(user_limit: Optional[int], is_max: bool, char_limit: Optional[int]) -> Optional[int]:
    """The length to aim for: the user's number when it is no ceiling, never above the hard cap."""
    if user_limit is None or is_max or user_limit <= 0:
        return None
    return min(int(user_limit), char_limit) if char_limit is not None else int(user_limit)


#: Each relative ask's share of the post's length (the planner prompt's old meaning).
RELATIVE_FACTORS = {
    "a_bit_shorter": 0.85, "shorter": 0.67, "much_shorter": 0.5,
    "a_bit_longer": 1.15, "longer": 1.5, "much_longer": 2.0,
}
#: The user's words for each, as the writer's brief says them.
RELATIVE_WORDS = {
    "a_bit_shorter": "a bit shorter", "shorter": "shorter", "much_shorter": "much shorter",
    "a_bit_longer": "a bit longer", "longer": "longer", "much_longer": "much longer",
}


def relative_factor(relative: str, percent: int = 0) -> Optional[float]:
    """The share of the post's length a relative ask keeps: a percentage the user named ("20% shorter"
    -> 0.8) wins over the words' own (:data:`RELATIVE_FACTORS`); None for no ask."""
    if percent:
        return 1 + percent / 100 if percent > -100 else None
    return RELATIVE_FACTORS.get(relative or "")


def relative_words(relative: str, percent: int = 0) -> str:
    """The ask in the user's terms, for the writer's brief ("20% shorter", "a bit shorter")."""
    if percent:
        return f"{abs(percent)}% {'shorter' if percent < 0 else 'longer'}"
    return RELATIVE_WORDS.get(relative or "", "")


def relative_direction(relative: str, percent: int = 0) -> str:
    """"shorter" / "longer" with no number: the reply's words when no length was measured."""
    factor = relative_factor(relative, percent)
    return "" if factor is None or factor == 1 else ("shorter" if factor < 1 else "longer")


def measured_change(lengths: list[int], network: str = "") -> str:
    """The reply's words for a length the code measured; a network's version is named ("X version now
    274 characters (was 296)": the open Threads tab still read 296)."""
    version = f"{network_name(network)} version " if network else ""
    return f"{version}now {lengths[1]:,} characters (was {lengths[0]:,})"


def asked_change(result: dict, note: str) -> str:
    """An updated post's change words: measured lengths when the code measured them, else a length
    ask's direction in code's words (a thread: no number), else the planner's ``note``. A length ask
    never says the note: "20% shorter" there was the planner's, the post was cut 8%."""
    network = str(result.get("network") or "")
    if result.get("lengths"):
        return measured_change(result["lengths"], network)
    if "length_ask" in result:
        ask = str(result.get("length_ask") or "")
        return f"{ask} {network_name(network)} version".strip() if network else ask
    return note


def relative_target(source_len: int, relative: str, char_limit: Optional[int], percent: int = 0) -> Optional[int]:
    """The length a relative ask aims for, from the post's own length and never above the hard cap;
    None when there is none to aim for (no ask, an empty post, or a cap that leaves no room to grow)."""
    factor = relative_factor(relative, percent)
    if factor is None or source_len <= 0:
        return None
    target = max(1, round(source_len * factor))
    if char_limit is not None:
        target = min(target, int(char_limit))
    if factor > 1 and target <= source_len + source_len // 20:
        return None  # the cap leaves no real room: the instruction alone asks for it, as before
    return target


def relative_band(source_len: int, target: int) -> tuple[int, int]:
    """A relative target's band: the target's own (±25%) narrowed to half the move either side, so a
    "bit shorter" that cut 3% (292 -> 282 against 248) or one that cut a third is a miss."""
    half = abs(source_len - target) // 2
    return max(target_floor(target), target - half), min(target_ceiling(target), target + half)


def _band(target: int, band: Optional[tuple[int, int]]) -> tuple[int, int]:
    return band or (target_floor(target), target_ceiling(target))


def in_band(length: int, target: int, band: Optional[tuple[int, int]] = None) -> bool:
    low, high = _band(target, band)
    return low <= length <= high


def target_section(
    target: int, char_limit: Optional[int], char_desc: Optional[str], platform: Optional[str],
    source_len: int, thread: bool, asked: str = "", band: Optional[tuple[int, int]] = None,
) -> str:
    """The edit brief's length section for a target (in place of ``_limit_section``); ``asked``: the
    relative ask's words ("a bit shorter") when the target is code's sizing of one."""
    per = "part" if thread else "post"
    low, high = _band(target, band)
    hard = f" HARD LIMIT: never more than {char_limit} characters ({char_desc})." if char_limit is not None else ""
    if asked and not thread and source_len > 0:  # the number is code's own: a share of the post says it, no band to hit
        change = (
            "Cut filler and the least important sentence; keep the core message and the requested change."
            if target < source_len else
            "Add substance that serves the post (a detail, an example, a sharper line), never filler "
            "and never a fact the post or the chat does not give."
        )
        return (
            f"\n\n## Length: the user's length\nThe user asked for it {asked}: about "
            f"{round(100 * target / source_len)}% of its length now (roughly {target} characters).{hard} "
            f"{LENGTH_BY_EYE} {change}"
        )
    wish = (f"The user asked for it {asked}: about {target} characters per {per}" if asked
            else f"The user asked for about {target} characters per {per}")
    section = (
        f"\n\n## Length: the user's length\n{wish}: "
        f"the result must land between ~{low} and ~{high}, as close to "
        f"{target} as reads well.{hard} {LENGTH_BY_EYE}"
        f"{counting_note(platform)}"
    )
    if not thread and source_len < target - target // 20:
        section += (
            f"\nThe current text is {source_len} characters: make it LONGER, by about {target - source_len}. "
            "Add substance that serves the post (a detail, an example, a sharper line), never filler "
            "and never a fact the post or the chat does not give."
        )
    elif not thread and source_len > target + target // 20:
        section += (
            f"\nThe current text is {source_len} characters: make it SHORTER, by about {source_len - target}. "
            "Cut filler and the least important sentence; keep the core message and the requested change."
        )
    return section


def target_miss(
    length: int, source_len: int, target: int, platform: Optional[str], asked: str = "",
    band: Optional[tuple[int, int]] = None,
) -> Optional[str]:
    """The writer's feedback for a result that missed the target, or None: outside its band, or
    further from it than the post was ("about 295" on 268 coming back 262, inside the band but
    shorter) unless the post already stood at the target (within 5%)."""
    away = abs(length - target) > abs(source_len - target) > target // 20
    if in_band(length, target, band) and not away:
        return None
    low, high = _band(target, band)
    verb = "Add" if length < target else "Cut"
    moved = f", {'shorter' if length < source_len else 'longer'} than the {source_len} it was," if away else ","
    wish = f"the user asked for it {asked}, about {target} characters" if asked else f"the user asked for about {target} characters"
    return (
        f"The result is {length} characters{moved} but {wish} "
        f"(between ~{low} and ~{high}).{counting_note(platform)} "
        f"{verb} about {abs(target - length)} characters and return the whole post."
    )
