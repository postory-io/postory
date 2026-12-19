"""Celery beat + routing wiring for the scheduling domain.

The beat entry is the *only* thing that makes auto-publishing happen — deleting an
entry, slowing its interval, or renaming a task silently stops the timer with no
error anywhere. And routing scheduler/publisher onto any queue but the default one
would strand every publish where no worker holds its credentials. These make both loud.
"""

from app.celery_app import celery_app


def test_check_due_posts_entry():
    """Delete or slow this entry and all auto-publishing silently stops."""
    assert celery_app.conf.beat_schedule["check-due-posts"] == {
        "task": "app.tasks.scheduler.check_due_posts",
        "schedule": 30.0,
    }


def test_scan_reminder_overdue_entry():
    assert celery_app.conf.beat_schedule["scan-reminder-overdue"] == {
        "task": "app.tasks.reminder_notifications.scan_reminder_overdue",
        "schedule": 60.0,
    }


def test_every_beat_task_is_registered():
    """A task rename that misses its beat entry turns the entry into a silent
    no-op — beat would keep firing a name nothing answers to."""
    registry = celery_app.tasks
    for name, entry in celery_app.conf.beat_schedule.items():
        assert entry["task"] in registry, (
            f"beat entry {name!r} -> {entry['task']!r} is not a registered task"
        )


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
