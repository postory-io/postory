"""Celery's clock and routing for the scheduling domain (the beat entries: ``test_beat_schedule_golden.py``).

Routing scheduler/publisher onto any queue but its own would strand every publish where no
worker holds its credentials, with no error anywhere.
"""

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
