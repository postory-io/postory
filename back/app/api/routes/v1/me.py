"""``GET /api/v1/me`` — who this key is: the MCP tool ``get_me``'s operation
(``mcp/tools_accounts.py``); ``PATCH /api/v1/me/notifications`` — which
emails and Telegram alerts the user gets: ``update_notification_settings``
(``mcp/notification_ops.py``). What an edition adds: ``me_edition``."""

from __future__ import annotations

from typing import Optional

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1 import me_edition
from app.api.routes.v1._common import op, public_router
from app.api.routes.v1.me_edition import MeAnswer
from app.api.routes.v1.me_models import NotificationSettings
from app.api.v1_invoke import invoke
from app.edition_text import sold
from app.services.videos import model_facts

router = public_router("Account")


class NotificationsAnswer(NotificationSettings):
    #: The switches this call changed (none: everything was already so).
    changed: list[str]


class UpdateNotificationsBody(BaseModel):
    """Only what is sent changes; at least one."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    setup_guidance_emails: Optional[bool] = Field(None, description="Setup tips and connection help emails.")
    problem_alert_emails: Optional[bool] = Field(
        None, description="Emails about the user's own account (failed posts, accounts to reconnect, media library "
        "space, payment problems).",
    )
    news_emails: Optional[bool] = Field(None, description="Postory news and announcements.")
    telegram_alerts: Optional[bool] = Field(
        None, description="Every in-app notification also sent to the linked Telegram chat.",
    )


@router.get("/me", response_model=MeAnswer, openapi_extra=op("get_me"))
# The plan, channels and storage parts are the selling edition's alone (``me_edition``).
@model_facts.doc(sold=sold(""", `plan`: the monthly plan or trial with the credits
    and X posts left in it (`credits_available`: every credit the account can spend now), `channels`: connected, paid and paused channels
    and the next monthly charge,
    and `storage`: media library space and its renewal"""))
async def get_me(caller: ApiCaller) -> Response:
    """The Postory account, its timezone, the scopes and the name of the key
    making the call, `notifications`: which Postory emails and Telegram
    alerts the user gets[[sold]]. Every `scheduled_at_local` in an answer is at that
    timezone's offset; a planned time sent with no offset
    (`scheduled_at`, `event_date`) is on that clock too."""
    return await invoke("get_me", caller)


@router.patch(
    "/me/notifications", response_model=NotificationsAnswer,
    openapi_extra=op("update_notification_settings", errors=(422,)),
)
async def patch_notifications(caller: ApiCaller, body: UpdateNotificationsBody) -> Response:
    """Turn the user's Postory emails and Telegram alerts on or off, as
    Settings → Notifications does; only what is sent changes, and nothing sent
    is `422 invalid_argument`. A value already so is a success. Linking
    Telegram is the user's, at `settings_url`. Answers the switches, with
    `changed`."""
    return await invoke("update_notification_settings", caller, **body.model_dump(exclude_none=True))


router.include_router(me_edition.router)
