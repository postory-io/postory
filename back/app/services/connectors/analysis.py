"""Connect-time analysis helpers shared by the Threads, X and Bluesky runners.

The vanished-connection check, the heartbeat that keeps a long fetch alive for
the reaper, and the best-effort LLM bio and voice profile. ``enrich_bio_best_effort``
reads ``analyze_bio_and_niches`` from THIS module's namespace at call time, so
a test fakes the LLM seam here (``app.services.connectors.analysis``).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection

logger = logging.getLogger(__name__)


def connection_vanished(db: Session, connection_id: UUID) -> bool:
    """True if this connection is no longer in the database.

    Background analysis outlives the request that started it, so the account can
    be disconnected — or the whole user deleted, which cascades — while a run is
    still fetching. The run then dies on its next ``commit()`` with a
    ``StaleDataError`` ("expected to update 1 row(s); 0 were matched"), or on its
    next attribute read with ``ObjectDeletedError``.

    Nothing went wrong and there is nobody left to report to, so callers use this
    to log the abort at INFO instead of paging us through product analytics with an ERROR
    and a full traceback.

    Call it only AFTER ``db.rollback()`` — a failed transaction can't run the
    query. Returns False if the check itself fails, so a real database outage
    still surfaces as the original ERROR rather than being swallowed as "oh, it
    was just deleted".
    """
    try:
        return (
            db.query(SocialConnection.id)
            .filter(SocialConnection.id == connection_id)
            .first()
        ) is None
    except Exception:
        return False


def _post_within_30d(p: dict) -> bool:
    """True if a stored post's timestamp/posted_at is within the last 30 days."""
    ts = p.get("timestamp") or p.get("posted_at")
    if not ts:
        return False
    if isinstance(ts, datetime):
        dt = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    else:
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            return False
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt >= datetime.now(timezone.utc) - timedelta(days=30)


BIO_AND_NICHES_PROMPT = """You must carefully read BOTH the profile bio AND all the posts below, then produce a JSON object with two fields.

Profile bio: {bio}

Recent posts ({post_count} posts):
{posts_text}

Return a JSON object with exactly two keys:

1. "bio" — A short creator bio (max 500 characters) that combines information from the profile bio and posts.
   - Create a full picture of the creator's identity, interests, niches and content themes.
   - Include general info like location, studies, work, achievements — but NOT dynamic info like current travel.
   - Don't put specific details like usage of some tools, services, some numbers from posts and so on
   - For example if user is runner, don't take from some post how many km they ran that day — that's not general BIO info!
   - If they wrote once about something, it doesn't mean they are an expert in that domain.
   - It can be an account of a company, brand, or service — don't always assume it's a person.
   - Do NOT start with "This is" or "Meet".
   - Do not use emojis.

2. "voice" — HOW this creator writes, so another writer can imitate them. Describe the posts above, never an ideal or generic style. Every field is a short, concrete sentence in English that names what you actually see, with a typical instance where it helps:
   - "tone": register and attitude (e.g. dry and ironic, first person, talks to the reader as "you", self-deprecating, no hype).
   - "punctuation": what they use and skip (e.g. no full stop at the end, em dashes, "..." trailing, many question marks, line breaks between sentences).
   - "casing": capitalisation habits (e.g. all lowercase, sentence case, CAPS for one emphasised word).
   - "length": typical post length and shape (e.g. one-liners under 100 characters, 3–5 short lines, threads).
   - "emoji": how often and which ones, or none.
   - "hashtags": how often and where, or none.
   - "phrases": 3–8 words or phrases they repeat (openers, sign-offs, slang, filler), copied exactly as written; [] if none repeat.
   - "examples": 3 of the posts above that show the style best, copied exactly (cut to 280 characters).
   - Write the descriptions in English whatever language the posts are in; keep phrases and examples in their original language.

STRICT RULES:
- Don't make up anything or make any assumptions when a user writes. For example, if a user writes that they are thinking about something, it doesn't mean that they are already doing it.
- Output ONLY valid JSON. Nothing else — no markdown, no code fences, no comments.
- Example format: {{"bio": "...", "voice": {{"tone": "...", "punctuation": "...", "casing": "...", "length": "...", "emoji": "...", "hashtags": "...", "phrases": ["..."], "examples": ["..."]}}}}"""


# Bump the row's heartbeat well inside both liveness windows that read it:
# the welcome wizard's 3-minute stall watchdog and the reaper's staleness cutoff.
ANALYSIS_HEARTBEAT_SECONDS = 45


async def await_with_heartbeat(
    db: Session,
    connection: SocialConnection,
    awaitable,
    *,
    interval: float = ANALYSIS_HEARTBEAT_SECONDS,
):
    """Await a long provider fetch while bumping the connection's ``updated_at``.

    ``updated_at`` is the liveness signal for the beat reaper, the retry
    endpoints' in-flight guard and the welcome wizard's stall watchdog. A
    multi-minute paginated fetch makes no commits, so without this a healthy
    run is indistinguishable from an orphaned one. Only safe around awaitables
    that never touch ``db`` themselves (pure HTTP fetches) — which is also what
    lets the heartbeat commit run in a worker thread while the fetch runs.
    """
    task = asyncio.ensure_future(awaitable)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=interval)
            if done:
                return task.result()
            try:
                connection.updated_at = datetime.now(timezone.utc)
                await asyncio.to_thread(db.commit)  # may wait on the row lock (see db_locks.py)
            except Exception:
                # The heartbeat is best-effort; a blip must not kill the fetch.
                db.rollback()
    except BaseException:
        # Covers task.result() re-raising a fetch failure (cancel is a no-op on
        # a done task) and the caller being cancelled mid-wait (the fetch must
        # not keep running detached).
        task.cancel()
        raise


async def enrich_bio_best_effort(connection, posts: list[dict], *, db: Session | None = None) -> bool:
    """Bio and voice profile in one model call, degrading instead of failing the run.

    An LLM hiccup here must not error the whole analysis: the fetched corpus is
    still worth completing, and the user can rebuild later. Keeps whatever
    ``enriched_bio`` and ``voice_profile`` the row already had. A rebuild writes
    the auto profile only: the user's edit (``voice_profile_override``) survives.

    ``db``: the session to end before the model call, so no transaction stays
    open across it (backend standards); the row's fields are read first.

    Returns whether the rebuild actually SUCCEEDED. Still best-effort — it never
    raises, because its connect-time callers genuinely want to continue without
    it — but a swallowed failure has to be visible to a caller that charges or
    stamps off it (``x_data/voice.py``).

    The account's posting language is read over the same posts beside it (
    the fact lives with the voice) and stored by its own guarded write, never
    over a language the user set; its failure fails nothing here.
    """
    from app.agents.graph.pipeline.account_language import read_with_voice
    from app.services.llm import LLMNotConfiguredError
    from app.services.voice_profile import build_voice_profile

    bio, platform, connection_id = connection.bio, connection.platform, connection.id
    language_source = getattr(connection, "posting_language_source", None)
    if db is not None:
        db.commit()
    language_read = asyncio.ensure_future(read_with_voice(connection_id, posts, language_source))
    try:
        result = await analyze_bio_and_niches(posts, bio)
    except LLMNotConfiguredError:
        # No model key on this stack (local, e2e): nothing was called, nothing failed.
        logger.info("Bio enrichment skipped for connection %s — no model provider configured", connection_id)
        return False
    except Exception:
        logger.error(
            "Bio enrichment failed for %s connection %s — continuing without it",
            platform,
            connection_id,
            exc_info=True,
        )
        return False
    finally:
        await asyncio.gather(language_read, return_exceptions=True)
    connection.enriched_bio = result["bio"]
    profile = build_voice_profile(result.get("voice"), posts, platform)
    if profile is not None:
        connection.voice_profile = profile
        connection.voice_refreshed_at = datetime.now(timezone.utc)
    return True


#: The voice profile's model (Haiku against Sonnet on real accounts).
VOICE_MODEL = "claude-haiku-5-5"

_VOICE_SCHEMA = {
    "type": "object",
    "properties": {
        "tone": {"type": "string"},
        "punctuation": {"type": "string"},
        "casing": {"type": "string"},
        "length": {"type": "string"},
        "emoji": {"type": "string"},
        "hashtags": {"type": "string"},
        "phrases": {"type": "array", "items": {"type": "string"}},
        "examples": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["tone", "punctuation", "casing", "length", "emoji", "hashtags", "phrases", "examples"],
    "additionalProperties": False,
}

_BIO_SCHEMA = {
    "type": "object",
    "properties": {"bio": {"type": "string"}, "voice": _VOICE_SCHEMA},
    "required": ["bio", "voice"],
    "additionalProperties": False,
}


async def analyze_bio_and_niches(posts: list[dict], bio: str | None, *, model: str = VOICE_MODEL) -> dict:
    """One LLM call: the enriched creator bio and the voice profile, ``{bio, voice}``."""
    posts_text = "\n\n".join(
        f"---\n{p.get('text', '')}"
        for p in posts
    )

    prompt = BIO_AND_NICHES_PROMPT.format(
        bio=bio or "(no bio)",
        posts_text=posts_text,
        post_count=len(posts),
    )
    logger.info("analyze_bio_and_niches: bio=%s, posts=%d, prompt_len=%d", bio[:80] if bio else None, len(posts), len(prompt))

    from app.services.llm import LLMError, get_llm_client

    parsed = await get_llm_client().complete(
        prompt,
        schema=_BIO_SCHEMA,
        model=model,
        purpose="connectors_bio",
        max_tokens=3000,
        # Hard cap: this runs inside connect-time analysis, where a hung
        # provider connection means the user's onboarding spinner never ends.
        timeout=120,
    )
    if not isinstance(parsed, dict):
        # Structured output always answers the schema; anything else is a fault.
        raise LLMError(f"connectors_bio: non-object answer ({type(parsed).__name__})")
    voice = parsed.get("voice")
    return {"bio": str(parsed.get("bio", "")).strip(), "voice": voice if isinstance(voice, dict) else None}
