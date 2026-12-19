"""An uploaded video read on the worker (``services/videos/notes.run``): its sound and frames taken out, one model
read, the note kept and charged."""

from uuid import UUID

from celery import shared_task

#: Taking the sound out (90 s), the frames and the read (100 s), inside the claim's own life (``notes.CLAIM_S``).
SOFT_TIME_LIMIT_S = 360
TIME_LIMIT_S = 420


@shared_task(name="app.tasks.video_notes.read_video_note", ignore_result=True,
             soft_time_limit=SOFT_TIME_LIMIT_S, time_limit=TIME_LIMIT_S)
def read_video_note(asset_id: str, claim_id: str, reservation_id: str) -> str:
    from app.services.videos import notes

    return notes.run(UUID(asset_id), UUID(claim_id), UUID(reservation_id))
