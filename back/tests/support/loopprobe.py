"""Opt-in diagnostic: which code creates an event loop and never closes it.

``pytest.ini`` filters ``ResourceWarning: unclosed event loop`` because pytest-asyncio
1.3.0 leaks one per process (see the comment there). That filter would also hide a leak
of *our* making, so this plugin exists to answer the question on demand:

    pytest tests/unit -p tests.support.loopprobe

It prints every distinct creation stack for a loop still open at session end. Anything
pointing into ``/app/app`` or ``/app/tests`` is ours and is a bug — a parked loop holds an
epoll fd, and the warning surfaces in whatever unrelated test the GC happens to run in,
which is why the leak that prompted this (``asyncio.new_event_loop()`` with no ``close()``
in one test file) was reported against four other files.

It patches the loop CLASS, not ``asyncio.new_event_loop``: the event-loop *policy*
instantiates the class directly, so patching the module-level factory misses those — which
is exactly how the pytest-asyncio leak stayed hidden through a first pass.
"""

import asyncio
import traceback

_CREATED: list[tuple[asyncio.AbstractEventLoop, str]] = []

#: A frame from one of these means the leak is ours, not a dependency's.
_OURS = ("/app/app/", "/app/tests/")


def pytest_configure(config):
    cls = asyncio.SelectorEventLoop
    real_init = cls.__init__

    def _spy_init(self, *a, **kw):
        real_init(self, *a, **kw)
        _CREATED.append((self, "".join(traceback.format_stack(limit=18))))

    cls.__init__ = _spy_init
    config._loopprobe_restore = (cls, real_init)


def pytest_unconfigure(config):
    cls, real_init = config._loopprobe_restore
    cls.__init__ = real_init

    leaked = [stack for loop, stack in _CREATED if not loop.is_closed()]
    print(f"\n=== LOOPPROBE: {len(_CREATED)} loops created, {len(leaked)} still open ===")

    seen: set[str] = set()
    ours = 0
    for stack in leaked:
        # Collapse identical creation sites; print each distinct one once.
        key = "".join(line for line in stack.splitlines() if "/app/" in line)
        if key in seen:
            continue
        seen.add(key)
        is_ours = any(p in stack for p in _OURS)
        ours += is_ours
        print(f"--- leaked loop ({'OURS — FIX IT' if is_ours else 'dependency'}):\n{stack}")
    print(f"=== LOOPPROBE: {len(seen)} distinct site(s), {ours} in our code ===")
