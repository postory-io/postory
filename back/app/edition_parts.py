"""What an edition adds to the core when its processes start. The open edition adds its link to Postory Cloud and
its weekly ping there (``tasks/copy_ping.py``).

The cloud edition has its own module at this path (see ``app/edition.py``): its routes, background tasks,
schedule and middleware. Each function runs once, as the process that needs it starts.
"""


def install_routes(app) -> None:
    """Mount this edition's routes, after the core's."""
    from app.api.routes.cloud_link import router

    app.include_router(router, prefix="/api")


def middleware() -> list[type]:
    """ASGI middleware that runs just outside the security headers, inside CORS."""
    return []


#: Request headers the web app may send cross-origin, past the core's.
CORS_HEADERS: tuple[str, ...] = ()

#: Modules whose Celery tasks the workers and beat register.
TASK_MODULES: tuple[str, ...] = ("app.tasks.cloud_sync", "app.tasks.copy_ping")

#: Task modules of ``app/tasks`` this edition never runs.
NOT_RUN: tuple[str, ...] = ()

#: Added to the core's beat schedule.
BEAT_SCHEDULE: dict[str, dict] = {
    "cloud-sync": {"task": "app.tasks.cloud_sync.sync_due", "schedule": 10.0, "options": {"expires": 10}},
    # Beat first runs a task one interval after it starts: a copy somebody tries for minutes must still be counted.
    "copy-ping": {"task": "app.tasks.copy_ping.ping", "schedule": 300.0, "options": {"expires": 300}},
}
