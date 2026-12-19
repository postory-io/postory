"""This copy's exchanges with Postory Cloud (``services/cloud_link``). The open edition's alone."""

from celery import shared_task

from app.database import SessionLocal

#: Every tick asks again for a link still due, so an unread ask is worth nothing after it.
TICK = 10


@shared_task(name="app.tasks.cloud_sync.sync_due", ignore_result=True, expires=TICK)
def sync_due() -> int:
    from app.services import ai_access
    from app.services.cloud_link import offer
    from app.services.cloud_link.link import follow_settings
    from app.services.cloud_link.sync import due

    offer.refresh()
    with SessionLocal() as db:
        follow_settings(db)
        ai_access.renew(db)
        users = due(db)
    for user_id in users:
        sync_one.apply_async((str(user_id),), expires=TICK)
    return len(users)


@shared_task(name="app.tasks.cloud_sync.sync_one", ignore_result=True, soft_time_limit=3600, time_limit=3660)
def sync_one(user_id: str) -> bool:
    from app.services.cloud_link.sync import run

    with SessionLocal() as db:
        return run(db, user_id)
