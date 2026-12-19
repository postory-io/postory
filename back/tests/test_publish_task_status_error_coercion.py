"""Regression: a failed publish task's error may be a structured HTTPException
detail dict (the 409 x_reauth_required body). PublishTaskStatus.error is typed
str; serializing a dict there used to raise ValidationError -> 500 on the status
endpoint -> the FE poller hung on "Publishing to X..." forever with no reconnect
modal. The schema must coerce any non-string error to a string.
"""

from app.schemas.publish_tasks import PublishTaskStatus


def test_dict_error_coerces_to_message_string():
    s = PublishTaskStatus(
        task_id="t1",
        status="failed",
        platform="x",
        error={"code": "x_reauth_required", "message": "Reconnect your X account to continue."},
        is_auth_error=True,
    )
    assert s.error == "Reconnect your X account to continue."


def test_dict_error_without_message_falls_back():
    s = PublishTaskStatus(task_id="t2", status="failed", platform="x", error={"code": "boom"})
    assert s.error == "boom"


def test_plain_string_and_none_unchanged():
    assert PublishTaskStatus(task_id="t3", status="failed", platform="x", error="nope").error == "nope"
    assert PublishTaskStatus(task_id="t4", status="processing", platform="x").error is None
