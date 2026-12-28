"""Celery's clock and routing for the scheduling domain (the beat entries: ``test_beat_schedule_golden.py``).

Routing scheduler/publisher onto any queue but its own would strand every publish where no
worker holds its credentials, with no error anywhere.
"""

import shelve
import signal

import pytest
from celery import Celery
from celery.apps.beat import Beat
from celery.beat import PersistentScheduler, Service

from app.celery_app import celery_app


def test_utc_is_enforced():
    """Every ``scheduled_at`` comparison in this domain assumes UTC."""
    assert celery_app.conf.timezone == "UTC"
    assert celery_app.conf.enable_utc is True


def test_only_publishing_leaves_the_default_queue():
    """Publishing has its own queue (its worker and its full env:
    tests/test_publish_queue.py); nothing else does.

    The turn workers run in containers that hold a *reduced* env — no
    TOKEN_ENCRYPTION_KEY, so nothing there can decrypt an OAuth token. A publish
    task routed there would not fail loudly; it would post with a ciphertext
    credential.
    """
    default = celery_app.conf.task_default_queue
    router = celery_app.amqp.router
    for name in (
        # A hop the agent task dispatches. It must land on the default queue: it
        # needs the Telegram bot token, which agent-worker does not hold.
        "app.tasks.telegram_send.send_telegram_notification",
    ):
        assert getattr(router.route({}, name).get("queue"), "name", default) == default, name
    assert {route["queue"] for route in celery_app.conf.task_routes.values()} == {"publish"}


class _SignalOnFree:
    def __del__(self):
        signal.raise_signal(signal.SIGTERM)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
@pytest.mark.parametrize("in_destructor", [True, False])
def test_a_stop_signal_ends_beat_cleanly_and_keeps_the_schedule(tmp_path, in_destructor):
    """Every deploy stops beat with SIGTERM. Python drops the SystemExit of a signal that
    lands in a destructor, and beat went on over its closed schedule file."""

    class Scheduler(PersistentScheduler):
        sent = 0

        def apply_entry(self, entry, producer=None):
            Scheduler.sent += 1
            if in_destructor:
                _SignalOnFree()
            else:
                signal.raise_signal(signal.SIGTERM)

    app = Celery("beat-stop", broker="memory://", set_as_current=False)
    app.conf.beat_schedule = {"every": {"task": "t", "schedule": 0.001}}
    path = str(tmp_path / "schedule")
    service = Service(app, schedule_filename=path, scheduler_cls=Scheduler)
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        Beat(app=app, quiet=True).install_sync_handler(service)
        service.start()
    finally:
        for signum, handler in before.items():
            signal.signal(signum, handler)

    assert Scheduler.sent == 1
    with shelve.open(path) as saved:
        assert saved["entries"]["every"].total_run_count == 1
