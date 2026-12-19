"""Per-account brute-force throttle for password login.

The only control on ``/auth/login`` was ``10/minute`` keyed on the client IP.
There was no per-account counter and no lockout, so a rotating proxy pool bought
10 guesses/minute *per IP* against a single account — 1,000 IPs is 10,000
guesses/minute at one high-value target, with no signal to its owner.

**A throttle, not a lock.** The obvious fix — 429 after N failures on an
address — hands anyone a way to lock any user out of their own account for the
cost of N requests, and addresses are cheap to harvest. So instead:

* failures are counted per address, in a coarse window;
* once the count is over the threshold, an escalating delay is applied
  *before* the password check — 1s, 2s, 4s, capped at 8s;
* an IP that has previously logged into that account successfully is exempt,
  so the real owner is not slowed down by an attacker hammering their address;
* the counter is cleared on every successful login.

The cost lands on the guesser, never on the owner, and the account is never
unusable. Keys are salted S digests, so a Redis dump does not enumerate
which addresses have accounts.

Fails **open** on a Redis error. A broken throttle must not be able to take
login down; the IP limit and the nginx auth zone are still in front of it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging

from app.config import settings

logger = logging.getLogger(__name__)

#: Failures on one address before the delay starts. Comfortably above what a
#: real person mistyping their own password produces.
FAILURE_THRESHOLD = 10

#: How long the failure counter and the known-good IP set live.
FAILURE_WINDOW_SECONDS = 15 * 60
KNOWN_IP_TTL_SECONDS = 30 * 24 * 60 * 60

#: Delay schedule once over the threshold, in seconds.
_MAX_DELAY_SECONDS = 8.0

#: Master switch for the *sleep*, flipped off for the test suite.
#:
#: The counters key on the address, so every test that posts a bad password for
#: the same fixture email shares one bucket and they accumulate across the
#: session — enough to make unrelated tests sleep 8s each and to push a
#: rate-limit assertion outside its own 1-minute window. Clearing the keys
#: between tests is the obvious alternative and is worse: under ``-n auto`` a
#: wholesale ``loginfail:*`` delete removes another worker's in-flight key, which
#: is exactly the race the email-cooldown suite hit.
#:
#: Counting is left ON so the bookkeeping is still exercised; only the wait is
#: skipped. `tests/integration/api/test_auth_hygiene.py` covers the delay
#: schedule directly.
ENABLED = True


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _digest(value: str) -> str:
    """Salted digest — the same construction as the IP hash (``rate_limit.hash_ip``).

    Never store the address itself: these keys sit in the same Redis the Celery
    broker uses, and the whole point of the feature is that "does this address
    have an account" is not something an attacker gets to learn.
    """
    salt = settings.ip_hash_salt or settings.jwt_secret_key
    return hashlib.sha256(f"{salt}:{value}".encode()).hexdigest()[:32]


def _fail_key(email: str) -> str:
    return f"loginfail:{_digest(email.strip().lower())}"


def _known_ip_key(email: str) -> str:
    return f"login_ok_ip:{_digest(email.strip().lower())}"


def _delay_for(failures: int) -> float:
    """1s after the threshold, doubling, capped — never unbounded."""
    over = failures - FAILURE_THRESHOLD
    if over <= 0:
        return 0.0
    return min(2.0 ** (over - 1), _MAX_DELAY_SECONDS)


async def throttle_login_attempt(email: str, ip: str) -> None:
    """Sleep proportionally to how hard this address is being guessed.

    Called immediately before the password check. Returns at once for a healthy
    account, for an IP that has signed into this account before, and for any
    Redis failure.
    """
    if not ENABLED:
        return

    try:
        r = _redis()

        # The owner's own device is never slowed down, however hard someone else
        # is hammering the address.
        if ip and r.sismember(_known_ip_key(email), _digest(ip)):
            return

        failures = int(r.get(_fail_key(email)) or 0)
    except Exception:
        # Fail open — a throttle outage must not become a login outage.
        return

    delay = _delay_for(failures)
    if delay <= 0:
        return

    logger.warning(
        "Throttling login for a heavily-guessed account: %s failures, %.1fs delay",
        failures,
        delay,
    )
    await asyncio.sleep(delay)


def record_login_failure(email: str) -> None:
    """Count a failed password attempt against the address."""
    try:
        r = _redis()
        key = _fail_key(email)
        # INCR then EXPIRE, so the window slides forward while an attack is live
        # rather than expiring mid-run and resetting the delay to zero.
        r.incr(key)
        r.expire(key, FAILURE_WINDOW_SECONDS)
    except Exception:
        return


def record_login_success(email: str, ip: str) -> None:
    """Clear the counter and remember the IP as one the owner really uses."""
    try:
        r = _redis()
        r.delete(_fail_key(email))
        if ip:
            key = _known_ip_key(email)
            r.sadd(key, _digest(ip))
            r.expire(key, KNOWN_IP_TTL_SECONDS)
    except Exception:
        return
