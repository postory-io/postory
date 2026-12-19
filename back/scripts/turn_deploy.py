"""What a deploy reads and sets on the chat turn queue.

    python -m scripts.turn_deploy running          # queued and running turns, one line
    python -m scripts.turn_deploy refuse on|off    # a rollback stops new sends first
    python -m scripts.turn_deploy drain --wait S   # until nothing is queued, running, held by a
                                                   # dead worker or a Stop half-closed (exit 1 past S)

No agent stack import: it runs in any back-side container in a second.
"""

from __future__ import annotations

import argparse
import sys
import time

from app.services import turn_queue


def counts() -> tuple[int, int, str]:
    """``(queued, everything else still owed, its line)``: running turns, a dead worker's
    turns not yet recovered (the sweep's) and Stops of queued turns not yet closed."""
    by_worker = turn_queue.running_count()
    queued, cancels = by_worker.pop("queued"), by_worker.pop("cancels")
    owed = sum(by_worker.values()) + cancels
    line = f"queued={queued} running={sum(by_worker.values())} cancels={cancels}"
    if by_worker:
        line += " (" + ", ".join(f"{w}={n}" for w, n in sorted(by_worker.items())) + ")"
    return queued, owed, line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("running")
    refuse = sub.add_parser("refuse")
    refuse.add_argument("state", choices=("on", "off"))
    drain = sub.add_parser("drain")
    drain.add_argument("--wait", type=float, default=610)
    args = parser.parse_args(argv)

    if args.cmd == "running":
        print(counts()[2])
        return 0
    if args.cmd == "refuse":
        r = turn_queue.get_redis()
        if args.state == "on":
            # No TTL would strand chat on a crashed rollback; an hour outlives any drain.
            r.set(turn_queue.REFUSE_KEY, "rollback", ex=3600)
        else:
            r.delete(turn_queue.REFUSE_KEY)
        print(f"refuse {args.state}")
        return 0
    deadline = time.monotonic() + max(0.0, args.wait)
    last = ""
    while True:
        queued, running, line = counts()
        if line != last:
            print(line, flush=True)
            last = line
        if not queued and not running:
            return 0
        if time.monotonic() >= deadline:
            print(f"not drained in {args.wait:.0f}s: {line}", file=sys.stderr)
            return 1
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
