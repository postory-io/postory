"""The harness's "kit" card — every v3 kit component in its states.

Not a served card: ``dev/kit.html`` goes through ``build.render_html`` (the
same CSS, bridge and kit every card gets) and draws whatever this module's
payload names, so the look can be judged in light and dark, desktop and 390px
before a real card uses it (``harness.py`` docstring: the screenshot commands).

The images are small crops of the landing's own photos (``dev/img/``, our
marketing assets, no user's), inlined as ``data:`` URIs: the harness CSP allows
``data:``, so the page needs no network. A real card only ever gets https URLs
on its CSP origins.

The posts follow ``_kit.js``'s documented payload shape, so a sibling card's
builder can copy one as its fixture.
"""

from __future__ import annotations

import base64
import json
from functools import lru_cache
from pathlib import Path

from app.mcp.widgets import PAYLOAD_KEY

IMG = Path(__file__).resolve().parent / "img"
KIT_PAGE = Path(__file__).resolve().parent / "kit.html"
URI = "ui://postory/kit.dev.html"

#: A host the card CSP never allows: the image is blocked and leaves no gap.
BLOCKED_IMAGE = "https://example.invalid/postory-kit-missing.jpg"


@lru_cache(maxsize=None)
def image(name: str) -> str:
    return "data:image/jpeg;base64," + base64.b64encode((IMG / f"{name}.jpg").read_bytes()).decode()


def _media(name: str) -> list[dict]:
    return [{"url": image(name), "type": "image"}]


KILN = {"platform": "x", "handle": "kilnstudio", "name": "Kiln Studio"}
ALL3 = ["x", "threads", "bluesky"]
LINK = "https://postory.example.com/calendar?post=00000000-0000-4000-8000-000000000001"


def _gpt_posts() -> list[dict]:
    rows = [
        ("Collection teaser", "2026-11-23T10:00:00Z", "spring-1",
         "Something new is taking shape at Kiln Studio. Our spring collection is all about thoughtful "
         "forms, everyday rituals, and pieces you'll want to reach for again and again. More soon."),
        ("Behind the scenes", "2026-11-25T10:00:00Z", "spring-2",
         "From the first sketch to the final glaze, every detail matters. We're working on Kiln "
         "Studio's spring collection with one idea in mind: make the everyday feel a little more special."),
        ("Community engagement", "2026-11-27T10:00:00Z", "spring-3",
         "Slow mornings. Favorite corners. Objects that make a space feel like yours. That's the "
         "feeling behind Kiln Studio's spring collection. What would you love to see in it?"),
    ]
    return [{"account": KILN, "networks": ALL3, "label": label, "text": text, "media": _media(img),
             "when": when, "tz": "UTC", "state": "scheduled", "link": LINK}
            for label, when, img, text in rows]


def _claude_posts() -> list[dict]:
    rows = [
        ("Announcement", "2026-11-20T10:00:00Z", "glaze-dip",
         "We're hosting a glaze workshop at Kiln Studio 🎨 One session to learn how glazes really work: "
         "dipping, brushing, layering colors, and what the kiln does to them."),
        ("The kiln reveal", "2026-11-22T10:00:00Z", "glaze-tiles",
         "Raw glaze looks nothing like the final color. A dull grey coat can come out of the kiln a deep ocean blue 🌊"),
        ("What you'll try", "2026-11-24T10:00:00Z", "spring-2",
         "What you'll try at the Kiln Studio glaze workshop:\n→ dipping vs. brushing\n→ layering two glazes "
         "for depth\n→ test tiles to preview results"),
        ("Community", "2026-11-26T10:00:00Z", "spring-3",
         "People at the table copying a colour combo someone found by accident."),
        ("Last call", "2026-11-28T10:00:00Z", "spring-1",
         "“Pick the exact colour of your own mug,” with a nudge to book."),
    ]
    return [{"account": KILN, "networks": ALL3, "label": label, "text": text, "media": _media(img),
             "when": when, "tz": "UTC", "state": "draft", "link": LINK}
            for label, when, img, text in rows]


LONG = ("Most studios hold back new glazes for a \"proper\" launch event. We think a mug should just go on "
        "sale.\n\nOur new speckled mugs go on sale Monday. No countdown, no teaser week. Just mugs, ready to "
        "use. If you want one, Monday is the day to look — and the speckle on each one is its own.")


def _states_posts() -> list[dict]:
    base = {"account": KILN, "networks": ALL3, "tz": "UTC", "link": LINK}
    return [
        {**base, "label": "Scheduled", "state": "scheduled", "when": "2026-11-23T10:00:00Z",
         "media": _media("spring-1"), "text": "Something new is taking shape at Kiln Studio."},
        {**base, "label": "Draft, no date", "state": "draft", "media": _media("glaze-dip"),
         "text": "We're hosting a glaze workshop at Kiln Studio. One session to learn how glazes really work."},
        {**base, "label": "Published", "state": "published", "when": "2026-11-18T09:30:00Z",
         "media": _media("glaze-tiles"), "text": "Raw glaze looks nothing like the final color.",
         "permalinks": {"x": "https://x.com/kilnstudio/status/1", "bluesky": "https://bsky.app/profile/kiln.bsky.social/post/3k"}},
        {**base, "label": "Failed", "state": "failed", "when": "2026-11-19T08:00:00Z",
         "media": _media("spring-2"), "text": "From the first sketch to the final glaze, every detail matters.",
         "error": "Threads refused the image: it is larger than 8 MB."},
        {**base, "label": "Publishing now", "state": "publishing", "when": "2026-11-19T18:00:00Z",
         "text": "Slow mornings. Favorite corners. Objects that make a space feel like yours."},
    ]


def _edge_posts() -> list[dict]:
    return [
        {"account": {"platform": "threads", "handle": "kiln.studio"}, "networks": ["threads"],
         "text": LONG, "when": "2026-11-24T09:00:00Z", "tz": "UTC", "state": "scheduled"},
        {"account": {"platform": "bluesky", "handle": "kiln.bsky.social", "name": "Kiln Studio",
                     "avatar_url": image("avatar")},
         "networks": ["bluesky"], "label": "Image blocked: no gap", "state": "draft",
         "media": [{"url": BLOCKED_IMAGE}], "text": LONG, "when": "2026-12-02T12:30:00Z", "tz": "UTC"},
        {"account": {"platform": "x", "handle": "kilnstudio", "name": "Kiln Studio",
                     "avatar_url": BLOCKED_IMAGE},
         "networks": ["x", "threads", "bluesky", "instagram", "facebook", "linkedin"],
         "label": "Avatar blocked: initials", "state": "scheduled", "when": "2027-01-05T15:00:00Z", "tz": "UTC",
         "media": [*_media("glaze-tiles"), *_media("spring-1"), *_media("spring-2")],
         "text": "Six networks, three images: the tiles stay on one line and the image counts the rest."},
        {"account": {"platform": "x", "handle": "kilnstudio", "name": "Kiln Studio"},
         "networks": ALL3, "label": "A thread with a first comment", "state": "scheduled",
         "when": "2026-11-25T10:00:00Z", "tz": "UTC", "parts": 4, "first_comment": True,
         "own_text": ["threads", "bluesky"], "media": [{"url": image("spring-3"), "type": "video",
                                                         "thumb_url": image("spring-3")}],
         "text": "1/ Four things we learned firing 300 test tiles this month. A thread 🧵"},
    ]


def payload(view: str) -> dict:
    gpt = {"header": {"title": "Postory", "summary": "3 posts · 9 deliveries scheduled",
                      "action": {"label": "Open calendar", "url": LINK}},
           "blocks": [{"kind": "strip", "posts": _gpt_posts()}]}
    claude = {"header": {"title": "Postory", "summary": "5 drafts saved · X, Threads, Bluesky"},
              "blocks": [{"kind": "strip", "posts": _claude_posts()}]}
    if view == "chatgpt":
        return {"widgets": [gpt]}
    if view == "claude":
        return {"widgets": [claude]}
    if view == "empty":
        return {"widgets": [{"header": {"title": "Postory", "summary": "No drafts"},
                             "blocks": [{"kind": "empty", "message": "No drafts yet.",
                                         "hint": "Ask to write a post and it lands here."}]}]}
    tones = [{"platform": p, "handle": h, "name": n} for p, h, n in (
        ("x", "kilnstudio", "Kiln Studio"), ("threads", "ana.makes", "Ana Makes"),
        ("bluesky", "mo.bsky.social", ""), ("instagram", "tiles_daily", "Tiles Daily"),
        ("facebook", "potters", "Potters Guild"), ("linkedin", "kiln-co", "Kiln Co"))]
    tones.append({"platform": "x", "handle": "kilnstudio", "name": "Kiln Studio", "avatar_url": image("avatar")})
    tones.append({"platform": "mastodon", "handle": "kiln", "name": "Kiln on Mastodon"})
    return {"widgets": [
        {**gpt, "caption": "landing · ChatGPT frame (scheduled, 3 networks)"},
        {**claude, "caption": "landing · Claude frame (drafts strip; the next card peeks)"},
        {"caption": "states · scheduled, draft (no date), published (tiles open the post), failed, publishing",
         "header": {"title": "Postory", "summary": "5 posts"},
         # Two strips of at most three, so a screenshot shows every state.
         "blocks": [{"kind": "strip", "posts": _states_posts()[:3]},
                    {"kind": "strip", "posts": _states_posts()[3:]}]},
        {"caption": "edge cases · text only (long), blocked image, 6 networks + 3 images, thread + first comment + own text + video",
         "header": {"title": "Postory", "summary": "4 posts"},
         "blocks": [{"kind": "strip", "posts": _edge_posts()[:2]},
                    {"kind": "strip", "posts": _edge_posts()[2:]}]},
        {"caption": "a lone card",
         "header": {"title": "Postory", "summary": "Draft saved · X"},
         "blocks": [{"kind": "strip", "posts": [{**_claude_posts()[0], "networks": ["x"]}]}]},
        {"caption": "network tiles 17 / 24 / 32 · state icons · avatars (tones, a picture, an unknown network)",
         "blocks": [{"kind": "nets", "platforms": ["x", "threads", "bluesky", "instagram", "facebook", "linkedin", "mastodon"],
                     "sizes": [17, 24, 32]},
                    {"kind": "states"}, {"kind": "avatars", "accounts": tones, "size": 32}]},
        {"caption": "empty", "header": {"title": "Postory", "summary": "No drafts"},
         "blocks": [{"kind": "empty", "message": "No drafts yet.", "hint": "Ask to write a post and it lands here."}]},
        {"caption": "error", "header": {"title": "Postory"},
         "blocks": [{"kind": "error", "message": "Postory couldn't load your drafts. Try again in a moment."}]},
        {"caption": "loading", "header": {"title": "Postory", "summary": "Loading…"},
         "blocks": [{"kind": "skeleton", "count": 3}]},
    ]}


def _result(view: str) -> dict:
    data = payload(view)
    return {"content": [{"type": "text", "text": json.dumps({"view": view})}], "isError": False,
            "_meta": {PAYLOAD_KEY: {"v": 1, "widget": "kit", **data}}}


def states(err) -> dict:
    args = {"view": "all"}
    tool = "kit"
    out = {name: {"tool": tool, "args": {"view": name}, "result": _result(name)}
           for name in ("full", "chatgpt", "claude", "empty")}
    out["full"]["args"] = args
    out["loading"] = {"tool": tool, "args": args, "result": None}
    out["error"] = {"tool": tool, "args": args, "result": err()}
    return out


__all__ = ["KIT_PAGE", "URI", "payload", "states"]
