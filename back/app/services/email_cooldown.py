"""Per-address cooldown for the unauthenticated transactional email senders.

The per-IP slowapi limits on ``/auth/register``, ``/auth/forgot-password`` and
``/auth/resend-verification`` only shape how fast *one caller* can push the
button. They say nothing about the address on the receiving end, so an attacker
with a proxy pool turns those endpoints into an unmetered mail-bomb aimed at a
third party's inbox — and every one of those messages is signed by Postory's
sending domain. The damage is not our uptime, it is our deliverability: spam
complaints on those sends degrade real transactional mail (verification, reset)
for every user.

This module caps the *victim* side: how often a given address may be mailed by a
given flow, no matter who asked. Two layers per ``(flow, address)``:

* **cooldown** — a burst collapses into a single message;
* **daily ceiling** — "wait out the cooldown, then send again" from a fresh IP
  pool still tops out at a handful of messages per address per day. This is the
  structural cap; the cooldown alone is just a burst filter.

Both are generous enough that a legitimate user who genuinely did not receive
the mail can resend a minute later, and several times over a day.

Failure mode: **CLOSED**. Every caller here is on a path whose HTTP response is
deliberately uniform (it must not become an account-enumeration oracle), so
suppressing a send costs the caller nothing observable — while failing open
would restore the exact flood this exists to stop the moment Redis hiccups.
That is the opposite of the slowapi limiter's ``swallow_errors=True``, which
fails open because it guards request *serving*; this guards a side effect that
leaves our infrastructure and lands in someone else's inbox.

Addresses are never stored in Redis in the clear — the key is a salted digest,
so a Redis dump is not a mailing list.
"""

from __future__ import annotations

import hashlib
import logging

import redis

from app.config import settings

logger = logging.getLogger(__name__)

# Flow names. `register` and `resend-verification` deliberately share ONE bucket:
# they deliver the same message to the same mailbox, so an attacker must not be
# able to double the volume by alternating between the two endpoints.
FLOW_VERIFICATION = "verify"
FLOW_PASSWORD_RESET = "pwreset"
# An unverified account moving to another address, keyed by the account rather
# than an address: each change mails a new inbox.
FLOW_EMAIL_CHANGE = "emailchange"

# (cooldown seconds, sends allowed per rolling 24h window)
_FLOW_POLICY: dict[str, tuple[int, int]] = {
    FLOW_VERIFICATION: (60, 5),
    FLOW_PASSWORD_RESET: (60, 5),
    FLOW_EMAIL_CHANGE: (60, 5),
}

_WINDOW_SECONDS = 24 * 60 * 60

_KEY_PREFIX = "emailcd"

# Reserve the cooldown slot and bump the daily counter in one round trip, so two
# concurrent requests for the same address cannot both observe "no cooldown set"
# and each send a mail. Returns 1 when the caller may send, 0 when it may not.
_RESERVE_SCRIPT = """
local cooldown_key = KEYS[1]
local window_key = KEYS[2]
local cooldown = tonumber(ARGV[1])
local cap = tonumber(ARGV[2])
local window = tonumber(ARGV[3])

if redis.call('EXISTS', cooldown_key) == 1 then
  return 0
end
local used = tonumber(redis.call('GET', window_key) or '0')
if used >= cap then
  return 0
end
redis.call('SET', cooldown_key, '1', 'EX', cooldown)
local total = redis.call('INCR', window_key)
if total == 1 then
  redis.call('EXPIRE', window_key, window)
end
return 1
"""


def _address_digest(email: str) -> str:
    """Salted digest of a normalised address — stable, and not reversible to a
    mailing list if the Redis instance is ever read by someone else."""
    salt = settings.ip_hash_salt or settings.jwt_secret_key
    normalised = (email or "").strip().lower()
    return hashlib.sha256(f"{salt}:email:{normalised}".encode()).hexdigest()[:32]


def cooldown_keys(flow: str, email: str) -> tuple[str, str]:
    """The (cooldown, daily-window) Redis keys for one address in one flow."""
    digest = _address_digest(email)
    return f"{_KEY_PREFIX}:{flow}:cd:{digest}", f"{_KEY_PREFIX}:{flow}:day:{digest}"


def release_email_send(flow: str, email: str) -> None:
    """Give back a reservation whose letter never went out, so the user may ask again at once (the daily
    count keeps it)."""
    from app.services.task_redis import get_redis

    try:
        get_redis().delete(cooldown_keys(flow, email)[0])
    except redis.RedisError:
        logger.warning("Email send cooldown could not be released", exc_info=True)


def try_reserve_email_send(flow: str, email: str) -> bool:
    """Claim the right to send one ``flow`` email to ``email``.

    Returns ``True`` when the send may proceed. Returns ``False`` when the
    address is inside its cooldown, has exhausted its daily ceiling, or Redis
    could not answer (fail closed — see the module docstring).

    Call this **before** any state the send depends on is rotated. Rotating a
    verification/reset token and then discovering the send is suppressed would
    invalidate the link the user already received and lock them out; reserving
    first means a suppressed attempt is a true no-op.
    """
    cooldown, cap = _FLOW_POLICY.get(flow, _FLOW_POLICY[FLOW_VERIFICATION])
    cooldown_key, window_key = cooldown_keys(flow, email)

    # Imported lazily so this module does not drag the Redis client into import
    # graphs (tests, Alembic) that never send mail.
    from app.services.task_redis import get_redis

    try:
        allowed = get_redis().eval(
            _RESERVE_SCRIPT,
            2,
            cooldown_key,
            window_key,
            cooldown,
            cap,
            _WINDOW_SECONDS,
        )
    except redis.RedisError:
        logger.error(
            "Email send cooldown unavailable, suppressing send (fail closed)",
            exc_info=True,
            extra={"failure_kind": "email_cooldown_unavailable", "flow": flow},
        )
        return False

    if not allowed:
        # Deliberately not an error: this is the control working. No address is
        # logged — the digest is enough to correlate without holding PII.
        logger.info(
            "Suppressed %s email: address is in cooldown or over its daily cap", flow
        )
        return False
    return True
