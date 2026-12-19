"""Turn worker health: its process preloaded the agent stack, beats (a fresh marker) and
holds its liveness key in Redis. No agent stack import: a health check
must stay light."""

import argparse
import json
import time

from app.services.agent_preload import readiness


def check() -> dict:
    status = readiness()
    if not status["ready"]:
        return status
    try:
        import redis

        from app.config import settings
        from app.services.turn_queue import alive_key

        client = redis.from_url(settings.redis_url, socket_timeout=2, socket_connect_timeout=2)
        try:
            alive = bool(client.exists(alive_key(status["worker_id"])))
        finally:
            client.close()
    except Exception as exc:
        return {"ready": False, "reason": "redis_unavailable", "error_type": type(exc).__name__}
    return status if alive else {**status, "ready": False, "reason": "no_liveness_key"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait", type=float, default=0)
    args = parser.parse_args()
    deadline = time.monotonic() + max(0, args.wait)
    while True:
        status = check()
        if status["ready"] or time.monotonic() >= deadline:
            print(json.dumps(status))
            return 0 if status["ready"] else 1
        time.sleep(min(1, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    raise SystemExit(main())
