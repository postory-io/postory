from pydantic import BaseModel


class NotificationPreferencesResponse(BaseModel):
    onboarding_enabled: bool
    digest_enabled: bool
    alerts_enabled: bool
    product_alerts_enabled: bool
    retention_enabled: bool
    news_enabled: bool
    telegram_enabled: bool
    # False on a server that sends no letters: the email settings have nothing to switch.
    mail_available: bool = True

    model_config = {"from_attributes": True}


class NotificationPreferencesUpdate(BaseModel):
    onboarding_enabled: bool | None = None
    digest_enabled: bool | None = None
    alerts_enabled: bool | None = None
    product_alerts_enabled: bool | None = None
    retention_enabled: bool | None = None
    news_enabled: bool | None = None
    telegram_enabled: bool | None = None
