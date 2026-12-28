import importlib
import logging

from celery import Celery, platforms
from celery.exceptions import WorkerLostError
from celery.signals import (
    after_setup_logger,
    beat_init,
    task_failure,
    task_revoked,
    worker_init,
    worker_process_init,
    worker_process_shutdown,
    worker_shutdown,
)

from app.config import settings
from app import edition_parts
from app.celery_schedule import BEAT_SCHEDULE
from app.services import error_reporting

# Same silencing as app/main.py: httpx logs the full request URL at INFO, and
# secrets travel in query strings (Threads long-lived-token exchange sends the
# Meta app client_secret + the user access token; Google token verification
# sends the ya29.* token). Celery reconfigures logging itself, so the worker
# does not leak today — pinned here anyway so a future logging change cannot
# silently reopen the hole.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

celery_app = Celery(
    "postory",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)
# set_as_current=True (default) only binds the app in the thread that imports it
# (celery's _tls.current_app is thread-local). FastAPI runs sync endpoints in
# a thread pool — in those worker threads shared_task.delay() would fall back
# to celery's default amqp:// app. set_default() publishes this app globally
# so cross-thread current_app resolves to us.
celery_app.set_default()

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    result_expires=3600,  # Task results expire after 1 hour
    task_ignore_result=False,
    # Recycle worker children to bound memory. The worker's embedding + LLM
    # steps are memory-heavy; without recycling a long-lived child accumulates
    # RSS until the host OOM-kills it (the failure that orphaned runs in dev).
    # Both checks run *between* tasks, so they never interrupt work in flight.
    worker_max_tasks_per_child=50,
    worker_max_memory_per_child=1_500_000,  # KiB (~1.5 GiB)
    # Publishing has its own queue and worker (a publish worker), so a due
    # post never waits behind a generation or an import; every other task runs on
    # the default queue. A dev, worktree or e2e worker consumes both
    # (``-Q celery,publish``). Chat turns are not Celery tasks: they run on the
    # turn worker (``python -m app.turn_worker``, Redis ``turns:queue``).
    task_routes={
        "app.tasks.publisher.*": {"queue": "publish"},
        "app.tasks.scheduler.check_due_posts": {"queue": "publish"},
    },
    beat_schedule=BEAT_SCHEDULE,
)

celery_app.autodiscover_tasks(["app.tasks"])


@worker_init.connect
def _init_error_reporting_in_worker(**kwargs):
    """Initialize product analytics + logging handler inside the Celery worker process.

    The SDK keys are configured by `setup_analytics_logging()` itself — see the
    note there. Do not re-add them here: a process that can attach the handler
    without configuring the client is exactly the bug that left celery-beat
    silent.
    """
    error_reporting.setup()


@worker_init.connect
def _freeze_parent_heap(**kwargs):
    """In the prefork parent, before it forks: move every object imported so far out of
    the collector's reach, so a child's GC never writes to (and copies) the pages it
    shares with the parent."""
    import gc

    gc.collect()
    gc.freeze()


@beat_init.connect
def _init_error_reporting_in_beat(**kwargs):
    """Same, for the `celery beat` process.

    Beat never emits `worker_init`, so before this existed it ran with an
    unconfigured (disabled) product analytics client. It does reach `after_setup_logger`,
    so the handler was attached and every record was silently dropped by the
    SDK — the worst of both worlds.
    """
    error_reporting.setup()


@beat_init.connect
def _stop_beat_after_its_tick(sender, **kwargs):
    """Replace Celery's own SIGTERM/SIGINT handler, which closes the schedule file
    and then raises SystemExit.

    Python drops an exception raised inside a destructor. A signal that lands in
    one (beat frees an AsyncResult after every task it sends) loses the
    SystemExit, and beat ticks on over the closed file: ``ValueError: invalid
    operation on closed shelf``. Here the stop flag is set first, so the loop
    ends after that tick even then, and ``Service.start`` saves and closes the
    schedule itself, once, on its way out.
    """

    def _stop(signum, frame):
        sender._is_shutdown.set()
        raise SystemExit

    platforms.signals.update(SIGTERM=_stop, SIGINT=_stop)


@after_setup_logger.connect
def _reattach_error_handler(**kwargs):
    """Re-attach the product analytics handler AFTER celery configures the root logger.

    celery's worker_hijack_root_logger (on by default) does `root.handlers = []`
    during worker startup, which happens *after* worker_init — so the handler
    installed there is silently thrown away and every logger.error() in the
    worker goes unreported. This signal fires once celery is done with the root
    logger, so the handler added here survives. Keep hijack enabled: it's what
    gives the worker its stdout/`docker logs` formatting.
    """
    error_reporting.setup()


@worker_process_init.connect
def _init_error_reporting_in_child(**kwargs):
    """Prefork children run the tasks — make sure they carry the handler too."""
    error_reporting.setup()


@worker_process_init.connect
def _configure_orm_mappers_in_child(**kwargs):
    """Configure the SQLAlchemy mapper registry at child start, not inside a task.

    The first ORM query in a fresh prefork child triggers `configure_mappers()`
    for the WHOLE registry — every model, every relationship — and that work is
    charged to whichever task happens to run first, inside its `soft_time_limit`.

    Measured on an idle box it is ~3 s; on a loaded one it is the difference
    between a publish and a `SoftTimeLimitExceeded`. Three of the four e2e
    children burned their entire 120 s budget there and every publish they
    picked up died before reaching the platform — which reads as "publishing is
    broken", not "the child was cold". Ungated, unlike the agent preload: this
    is bounded work every child needs before its first query anyway.

    Never raises: a child that cannot preconfigure must still boot and simply
    pays the cost lazily, exactly as before.
    """
    try:
        from sqlalchemy.orm import configure_mappers

        import app.models  # noqa: F401 — every mapper must be imported first

        configure_mappers()
    except Exception:
        logging.getLogger(__name__).exception(
            "ORM mapper preconfiguration failed; the child's first query pays it"
        )


@worker_shutdown.connect
def _shutdown_error_reporting_in_worker(**kwargs):
    """Flush pending product analytics events before the worker exits."""
    error_reporting.shutdown()


@worker_process_shutdown.connect
def _flush_error_reporting_in_child(**kwargs):
    """Flush before a prefork child exits.

    `worker_shutdown` only fires in the parent. With `worker_max_tasks_per_child`
    recycling children, a child that dies with events still sitting in the
    BufferedConsumer's queue takes them with it — so the errors from the task
    that tripped the recycle were exactly the ones being lost.
    """
    error_reporting.flush()


def _is_expected_plan_outcome(exception) -> bool:
    """Whether this is the plan/access layer answering "no", not a failure.

    Over HTTP these three never reach Error Tracking — `app/main.py` registers a
    handler per class that turns them into a 403/429 the frontend renders as an
    upgrade dialog. Off the request path there was no such filter, so the SAME
    outcome for the SAME user became a product analytics issue purely because a Celery task
    was the caller: a lapsed account's auto-run raised `SubscriptionRequired` and
    landed in the Active list next to real bugs.

    Only the exception itself is inspected, never its `__cause__`/`__context__`:
    a plan exception wrapped inside something else means the wrapper failed, and
    that is a real failure worth reporting.

    Whether the user *noticed* is a product concern the callers already own —
    `app/tasks/auto_runs.py` alerts on `LimitExceeded`/`FeatureLocked` and pauses
    silently on `SubscriptionRequired`. Error Tracking is not that channel.
    """
    try:
        from app.services.access import SubscriptionRequired
        from app.services.plan_limits import FeatureLocked, LimitExceeded
    except Exception:  # pragma: no cover - import cycle/partial boot
        return False
    return isinstance(exception, (SubscriptionRequired, LimitExceeded, FeatureLocked))


@task_failure.connect
def _on_task_failure(sender=None, task_id=None, exception=None, traceback=None,
                     args=None, kwargs=None, **kw):
    """Capture Celery task failures to product analytics Error Tracking.

    User-id resolution is task-name aware:
      - publish_scheduled_post(scheduled_post_id) — look up user_id from DB.
      - publish_post_task(user_id, post_id, platform, ...) — args[0].
      - others — kwargs["user_id"] if present, else None.
    """
    if not error_reporting.enabled() or exception is None:
        return
    if _is_expected_plan_outcome(exception):
        return
    # If the task already called logger.error(..., exc_info=True), the product analytics
    # logging handler captured the exception and tagged it (`_analytics_captured`).
    # Walk the cause chain too — a task that wraps the original error before
    # re-raising leaves the tag on the inner exception, not the outer one.
    def _was_captured(exc) -> bool:
        seen = set()
        cur = exc
        while cur is not None and id(cur) not in seen:
            if getattr(cur, "_analytics_captured", False):
                return True
            seen.add(id(cur))
            cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        return False
    if _was_captured(exception):
        return
    try:
        task_args = args or ()
        task_kwargs = kwargs or {}
        task_name = sender.name if sender else ""

        user_id = task_kwargs.get("user_id")

        # publish_post_task signature: (user_id, post_id, platform, connection_id, ...)
        if user_id is None and task_name.endswith(".publish_post_task"):
            user_id = task_args[0] if task_args else None

        # publish_scheduled_post signature: (scheduled_post_id) — look up.
        if user_id is None and task_name.endswith(".publish_scheduled_post"):
            scheduled_post_id = task_args[0] if task_args else None
            if scheduled_post_id:
                # Signal handler runs outside any request — open a fresh session
                # and swallow lookup errors so we don't recurse on failure.
                try:
                    from app.database import SessionLocal
                    from app.models.scheduled_post import ScheduledPost

                    db = SessionLocal()
                    try:
                        sp = (
                            db.query(ScheduledPost.user_id)
                            .filter(ScheduledPost.id == scheduled_post_id)
                            .first()
                        )
                        if sp:
                            user_id = sp[0]
                    finally:
                        db.close()
                except Exception:
                    user_id = None

        props = {
            "source": "celery",
            "environment": settings.environment,
            "task_name": task_name or "unknown",
            "task_id": task_id,
        }
        # Extract context from task arguments by task name
        if task_name.endswith(".publish_post_task"):
            props["platform"] = task_kwargs.get("platform") or (task_args[2] if len(task_args) > 2 else None)
            props["post_id"] = task_kwargs.get("post_id") or (task_args[1] if len(task_args) > 1 else None)
        elif task_name.endswith(".publish_scheduled_post"):
            props["scheduled_post_id"] = task_args[0] if task_args else None
        # Remove None values
        props = {k: str(v) for k, v in props.items() if v is not None}

        error_reporting.capture_exception(
            exception,
            distinct_id=str(user_id) if user_id else "celery",
            properties=props,
        )
        # Flush eagerly: the worker may be SIGKILLed (OOM, autoscale) before
        # the BufferedConsumer's next periodic flush, which would drop the
        # exception we just queued.
        try:
            error_reporting.flush()
        except Exception:
            pass
    except Exception:
        pass


@task_revoked.connect
def _on_task_revoked(sender=None, request=None, terminated=None, signum=None, **kw):
    """Capture worker-kill terminations that bypass task_failure.

    When a task is killed by a signal (OOM SIGKILL, soft/hard time-limit,
    container shutdown), Celery emits task_revoked with terminated=True but
    task_failure never fires — the worker process dies before it can.
    """
    if not terminated or not error_reporting.enabled():
        return
    # SIGTERM is the signal we send for *intentional* cancellations
    # (user clicks stop, a run auto-cancels, deploy graceful shutdown).
    # Skip those — only report hard kills (SIGKILL/OOM, SIGABRT, etc).
    signum_str = str(signum) if signum is not None else ""
    if signum in (15, "15") or "SIGTERM" in signum_str:
        return
    try:
        task_name = getattr(request, "task", "unknown") if request else "unknown"
        task_id = getattr(request, "id", None) if request else None

        user_id = (getattr(request, "kwargs", None) or {}).get("user_id")

        props = {
            "source": "celery",
            "environment": settings.environment,
            "task_name": str(task_name),
            "task_id": str(task_id) if task_id else None,
            "signal": str(signum) if signum is not None else None,
            "kind": "worker_killed",
            "failure_kind": "worker_killed",
            "user_id": str(user_id) if user_id else None,
        }
        props = {k: v for k, v in props.items() if v is not None}

        error_reporting.capture_exception(
            WorkerLostError(f"Task killed by signal {signum}"),
            distinct_id=str(user_id) if user_id else "celery",
            properties=props,
        )

        try:
            error_reporting.flush()
        except Exception:
            pass
    except Exception:
        pass


# Explicitly import tasks to ensure registration
import app.tasks.publisher  # noqa: F401, E402
import app.tasks.scheduler  # noqa: F401, E402
import app.tasks.connection_auth_alerts  # noqa: F401, E402
import app.tasks.agent  # noqa: F401, E402
import app.tasks.connection_reaper  # noqa: F401, E402
import app.tasks.agent_orphan_sweep  # noqa: F401, E402
import app.tasks.reminder_notifications  # noqa: F401, E402
import app.tasks.repeat_posts  # noqa: F401, E402
import app.tasks.auto_plug  # noqa: F401, E402
import app.tasks.telegram_send  # noqa: F401, E402
import app.tasks.retention  # noqa: F401, E402
import app.tasks.user_purge  # noqa: F401, E402
import app.tasks.bluesky_tokens  # noqa: F401, E402
import app.tasks.media_cleanup  # noqa: F401, E402
import app.tasks.media_faststart  # noqa: F401, E402
import app.tasks.media_audio  # noqa: F401, E402
import app.tasks.token_refresh  # noqa: F401, E402
import app.tasks.mcp_emails  # noqa: F401, E402
import app.tasks.x_import  # noqa: F401, E402
import app.tasks.webhooks  # noqa: F401, E402
import app.tasks.feeds  # noqa: F401, E402
import app.tasks.generation_media  # noqa: F401, E402
import app.tasks.images  # noqa: F401, E402
import app.tasks.videos  # noqa: F401, E402
import app.tasks.video_notes  # noqa: F401, E402
import app.tasks.connector_revoke  # noqa: F401, E402
import app.tasks.tool_connector_revoke  # noqa: F401, E402
import app.tasks.youtube_data  # noqa: F401, E402
import app.tasks.who_asked  # noqa: F401, E402

for _module in edition_parts.TASK_MODULES:
    importlib.import_module(_module)
