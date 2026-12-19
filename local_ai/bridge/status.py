"""Each provider's readiness: a cheap check (no model call), cached a few seconds, corrected by what calls see."""
import threading
import time

from .common import Call, ClientGone, BridgeError, iso


class Board:
    def __init__(self, settings, checks, reads_limits=()):
        self.settings = settings
        self.reads_limits = set(reads_limits)  # providers whose own check sees the usage limit (SPEC.reads_limits)
        self.checks = checks  # provider -> callable() -> (state, resets_at_epoch, detail)
        self.lock = threading.Lock()
        self.cache = {}  # provider -> (monotonic time, state dict)
        self.limited_until = {}  # provider -> epoch a call saw the limit lift, or 0 when unknown
        self.check_locks = {p: threading.Lock() for p in checks}

    def note_limited(self, provider, resets_at=None):
        with self.lock:
            self.limited_until[provider] = float(resets_at or 0) or time.time() + 300
            self.cache.pop(provider, None)

    def note_allowed(self, provider):
        with self.lock:
            if self.limited_until.pop(provider, None) is not None:
                self.cache.pop(provider, None)

    def forget(self, provider):
        with self.lock:
            self.cache.pop(provider, None)

    def peek(self, provider):
        """The cached state when still fresh, else None: never runs a check."""
        with self.lock:
            hit = self.cache.get(provider)
            if hit and time.monotonic() - hit[0] < self.settings.status_ttl:
                return hit[1]["state"]
        return None

    def _limit(self, provider):
        until = self.limited_until.get(provider)
        if until and until > time.time():
            return until
        self.limited_until.pop(provider, None)
        return None

    def get(self, provider, fresh=False, call=None):
        call = call or Call(15)
        call.check()
        with self.lock:
            hit = self.cache.get(provider)
            if hit and not fresh and time.monotonic() - hit[0] < self.settings.status_ttl:
                return dict(hit[1])
        check_lock = self.check_locks[provider]
        while not check_lock.acquire(timeout=min(.05, call.remaining())):
            call.check()
        try:
            call.check()
            with self.lock:
                hit = self.cache.get(provider)
                if hit and not fresh and time.monotonic() - hit[0] < self.settings.status_ttl:
                    return dict(hit[1])
            try:
                state, resets_at, detail, *account = self.checks[provider](call)
                call.check()
            except (ClientGone, BridgeError):
                raise
            except Exception:  # a broken check reads as a service that does not work, never a crash
                state, resets_at, detail, account = "unavailable", None, f"The {provider} CLI could not be checked.", []
            with self.lock:
                if provider in self.reads_limits and state != "limited":
                    self.limited_until.pop(provider, None)  # the provider itself says the limit is gone
                until = self._limit(provider)
                if state == "ready" and until:
                    state, resets_at, detail = "limited", until, "The subscription's usage limit is reached."
                elif state == "limited":
                    self.limited_until[provider] = float(resets_at or 0) or time.time() + 300
                out = {"state": state, "resets_at": iso(resets_at) if state == "limited" else None,
                       "detail": detail, "account": account[0] if account else None}
                self.cache[provider] = (time.monotonic(), out)
                return dict(out)
        finally:
            check_lock.release()

    def all(self, providers=None):
        selected = tuple(self.checks) if providers is None else tuple(providers)
        results = {}
        def get(provider):
            try:
                results[provider] = self.get(provider)
            except BridgeError:
                # A check slower than its deadline under load says nothing new: its last known state stands, so a
                # busy bridge never reads as "Local AI isn't running". None known: unavailable.
                with self.lock:
                    hit = self.cache.get(provider)
                    until = self._limit(provider)
                if hit:
                    results[provider] = dict(hit[1])
                    return
                if until:
                    results[provider] = {"state": "limited", "resets_at": iso(until),
                                         "detail": "The subscription's usage limit is reached.", "account": None}
                    return
                results[provider] = {"state": "unavailable", "resets_at": None,
                                     "detail": "The subscription check did not answer in time.", "account": None}
        threads = [threading.Thread(target=get, args=(p,)) for p in selected]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return {"providers": {p: results[p] for p in selected}}
