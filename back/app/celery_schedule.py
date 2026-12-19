"""The existing Celery beat schedule, kept separate from worker lifecycle hooks."""

from celery.schedules import crontab

from app import edition_parts


BEAT_SCHEDULE = {
    "check-due-posts": {
        "task": "app.tasks.scheduler.check_due_posts",
        "schedule": 30.0,
    },
    # (retry-failed-result-emails was removed once no live letter was left on
    # its retry list — removed keys, never renamed, per the frozen-schedule-key
    # convention. A letter that needs a re-drive carries its own retry task,
    # as tasks/media_storage.py and tasks/channel_plans.py do.)
    "notify-expired-connections": {
        "task": "app.tasks.connection_auth_alerts.send_connection_auth_alerts",
        "schedule": 300.0,
    },
    # Daily candidate scan; each trialing/paid Bluesky connection is rotated
    # at most weekly. Authenticated actions still refresh just-in-time.
    "refresh-bluesky-tokens": {
        "task": "app.tasks.bluesky_tokens.refresh_bluesky_tokens",
        "schedule": crontab(hour=2, minute=20),
    },
    # Safety net for inactive users: refresh Threads/Instagram/LinkedIn/Pinterest tokens that are
    # inside their pre-expiry window, then the Redis-debounced profile sweep.
    # Was a `back` lifespan loop; moved here so the cadence survives deploys
    # and so uvicorn can run >1 worker without four sweeps racing over
    # single-use refresh tokens.
    "refresh-expiring-tokens": {
        "task": "app.tasks.token_refresh.sweep_tokens_and_profiles",
        "schedule": crontab(hour=2, minute=15),
    },
    # YouTube's data rules (``connectors/youtube_data``): each
    # channel and its video ids re-read weekly, a channel not re-read inside 30
    # days removed. Every 6 hours, this pass and the probe below ask Google
    # whether each grant lives: a dead one's channel goes within a day.
    "sweep-youtube-data": {
        "task": "app.tasks.youtube_data.sweep_youtube_data",
        "schedule": crontab(hour=2, minute=40),
    },
    "probe-youtube-grants": {
        "task": "app.tasks.youtube_data.probe_youtube_grants",
        "schedule": crontab(hour="8,14,20", minute=40),
    },
    # Reclaims R2 objects from presigned uploads the client never confirmed.
    # Was a 24h lifespan loop that restarted every deploy (so never fired),
    # then hourly to match the 1h pending cutoff the sweeper applies.
    #
    # Every 10 minutes: an attacker can mint 60 presigned
    # URLs/minute and PUT arbitrarily large objects and never confirm them
    # (R2 cannot bind a size on a presigned PUT), so the gap between "eligible
    # to reclaim" and "reclaimed" is a pure storage-cost lever — hourly made
    # it up to 60 minutes wide on top of the cutoff, this makes it 10. The 1h
    # cutoff in app/services/media.py still dominates total lifetime and is a
    # separate change. The sweep is an indexed query plus a delete per orphan,
    # so 6x the cadence costs nothing when there is nothing to do.
    "cleanup-media": {
        "task": "app.tasks.media_cleanup.cleanup_media",
        "schedule": crontab(minute="*/10"),
    },
    # Channel refresh runs hold a credit at create and settle when they land,
    # so one orphaned by a dead worker holds the owner's credit AND blocks the
    # connection's single active-run slot. (There is no automatic refresh: the
    # hourly account-data auto-update sweep went)
    "xdata-reap-stale-runs": {
        "task": "app.tasks.x_import.reap_stale_x_data_runs",
        "schedule": 60.0,
    },
    # Connect-time analyses run as in-process FastAPI BackgroundTasks, so a
    # `back` redeploy kills them with the row stuck on "processing" and the
    # welcome wizard spinning forever. Flip those to a retryable error.
    "reap-stale-connection-analyses": {
        "task": "app.tasks.connection_reaper.reap_stale_connection_analyses",
        "schedule": 300.0,
    },
    # Rescue a chat turn whose worker died while no page polls it, and requeue one a restarted
    # worker had reserved: every 15 s, so a dead turn is said within ~45 s of its
    # last heartbeat (HEARTBEAT_TTL 30 s) even with the tab closed.
    "sweep-orphaned-agent-turns": {
        "task": "app.tasks.agent_orphan_sweep.sweep_orphaned_turns",
        "schedule": 15.0,
    },
    # Send the next part of every thread waiting between parts once it is due:
    # the cursor and lease rules are tasks/publisher/chain.py.
    "continue-part-chains": {
        "task": "app.tasks.publisher.continue_part_chains",
        "schedule": 30.0,
    },
    # Auto-plug: read the likes of each published post whose
    # check is due and send its reply / repost once it reaches its threshold
    # (services/plugs/check.py holds the schedule, lease and exactly-once rules).
    "check-auto-plugs": {
        "task": "app.tasks.auto_plug.check_auto_plugs",
        "schedule": 60.0,
    },
    # Outgoing webhooks: enqueue the deliveries that are due — a
    # retry, or one whose after-commit enqueue was lost (tasks/webhooks.py).
    "webhooks-sweep": {
        "task": "app.tasks.webhooks.sweep_webhooks",
        "schedule": 60.0,
    },
    # RSS feeds to Studio drafts: poll the feeds due, then draft each
    # new item through the Studio, one turn at a time per user (tasks/feeds.py).
    "poll-feeds": {
        "task": "app.tasks.feeds.poll_feeds",
        "schedule": 3600.0,
    },
    # A feed item whose finish chain died with its worker (an OOM kill, a restart)
    # stayed ``drafting`` and held the user's feed queue until the 30-min expiry and
    # the next poll (11-16 QA): finish or fail it, then start the next item.
    "feeds-reap-lost-drafts": {
        "task": "app.tasks.feeds.reap_lost_feed_drafts",
        "schedule": 120.0,
    },
    # Make each repeating post's next copy once it is within a day:
    # the rules are services/posts/repeat.py.
    "spawn-repeat-posts": {
        "task": "app.tasks.repeat_posts.spawn_repeat_posts",
        "schedule": 300.0,
    },
    # Fail direct-publish (PublishTask) rows orphaned by a dead/restarted
    # worker so a stuck 'pending' row never permanently burns a per-cycle
    # direct-publish slot.
    "reap-stale-publish-tasks": {
        "task": "app.tasks.publisher.reap_stale_publish_tasks",
        "schedule": 120.0,
    },
    # (scan-calendar-overdue was removed with calendar tasks)
    # Nudge users about reminder-mode scheduled posts that went overdue.
    # Short interval — a "time to post now" reminder should be timely, and
    # the query is index-backed + cheap.
    "scan-reminder-overdue": {
        "task": "app.tasks.reminder_notifications.scan_reminder_overdue",
        "schedule": 60.0,
    },
    # Rolling 90-day retention for personal data: purge old email provider
    # events, redact PII out of stripe_events
    # payloads, and reap ADK chat rows orphaned by a failed erasure. Low
    # traffic hour, and every rule is idempotent. See app/tasks/retention.py
    # for what it deliberately does NOT sweep.
    "enforce-retention": {
        "task": "app.tasks.retention.enforce_retention",
        "schedule": crontab(hour=3, minute=30),
    },
    # MCP housekeeping: unconsented DCR client rows, dead refresh tokens,
    # audit rows past 180 days. Deliberately its OWN entry rather than a
    # rule inside enforce_retention — that task carries the compliance
    # rules the published 90-day policy rests on, and this one must not be
    # able to roll them back. 20 minutes later, same low-traffic hour.
    "purge-mcp-junk": {
        "task": "app.tasks.retention.purge_mcp_junk",
        "schedule": crontab(hour=3, minute=50),
    },
    **edition_parts.BEAT_SCHEDULE,
}
