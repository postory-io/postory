"""What a person reads when nobody pays for the AI here: no key, a wrong or a spent one, or a linked Postory
Cloud account with no credits left."""

from app.config import settings

#: Where the linked account's credits are added: a 402 from Postory Cloud (no credits, an unpaid earlier call, a
#: trial or plan that ended) lands on the same failure as a spent account here.
CLOUD_BILLING = f"{settings.postory_cloud_url.rstrip('/')}/settings/billing"

_FIX = ("Its administrator checks OPENROUTER_API_KEY in the server's .env file, or links this server to a Postory "
        f"Cloud account under Settings → Postory Cloud and uses that account's credits ({CLOUD_BILLING}).")

#: The chat's failed turn: its headline and what to do.
CHAT = ("This server has no working AI key for this.", _FIX)
CHAT_UK = ("На цьому сервері немає робочого ключа ШІ для цього.",
           "Адміністратор має перевірити OPENROUTER_API_KEY у файлі .env на сервері або прив'язати сервер до акаунта "
           f"Postory Cloud у Налаштування → Postory Cloud і користуватися його кредитами ({CLOUD_BILLING}).")
IMAGE = f"This server has no working AI key for images. {_FIX}"
VIDEO = f"This server has no working AI key for this video model. {_FIX} The fal.ai models need FAL_KEY."
#: The chat's failed turn when its AI goes through a linked Postory Cloud account, which refused it: what that
#: account needs, never a key to set here (an ended plan read as a broken server).
CLOUD_CHAT = ("Your Postory Cloud account has no credits left for this, or its plan has ended.",
              f"Renew the plan or add credits at {CLOUD_BILLING}, then try again.")
CLOUD_CHAT_UK = ("На акаунті Postory Cloud закінчились кредити на це, або його план завершився.",
                 f"Поновіть план або додайте кредити на {CLOUD_BILLING} і спробуйте ще раз.")
#: The same when the cloud refuses this copy's key itself (paused or revoked there): a plan or credits would not help
#: (a stopped key read "no credits left", so its owner went to buy them).
CLOUD_KEYS = f"{settings.postory_cloud_url.rstrip('/')}/settings/api-keys"
CLOUD_KEY = ("This server's Postory Cloud key is paused or revoked.",
             f"Its owner makes a new key at {CLOUD_KEYS} and pastes it in Settings → Postory Cloud.")
CLOUD_KEY_UK = ("Ключ Postory Cloud цього сервера призупинено або відкликано.",
                f"Власник створює новий ключ на {CLOUD_KEYS} і вставляє його в Налаштування → Postory Cloud.")


def _cloud_link():
    """``(goes through the cloud, the cloud refused the link's key)``: whether the chat's AI goes through the owner's
    linked Postory Cloud account (no OpenRouter key of this server's own), and whether the link's last exchange was
    refused for its key. Read on a failure only; never raises."""
    from app.edition import CLOUD

    from app.services import ai_access

    if CLOUD or ai_access.own_openrouter() or settings.registration_enabled:
        return False, False
    try:
        from app.database import SessionLocal
        from app.models.install_owner import InstallOwner
        from app.models.sync import CloudLink
        from app.services.cloud_link.client import KEY_REFUSED

        with SessionLocal() as db:
            owner = db.get(InstallOwner, 1)
            link = db.get(CloudLink, owner.user_id) if owner and owner.user_id else None
            if link is None or not link.use_ai:
                return False, False
            return True, link.error_code in (KEY_REFUSED, "app_paused")
    except Exception:  # noqa: BLE001 - the plain line, then
        return False, False


def chat(language: str = "en") -> tuple[str, str]:
    """The chat's failed turn with nobody paying for its AI: (headline, what to do)."""
    cloud, key_refused = _cloud_link()
    if key_refused:
        return CLOUD_KEY_UK if language == "uk" else CLOUD_KEY
    if cloud:
        return CLOUD_CHAT_UK if language == "uk" else CLOUD_CHAT
    return CHAT_UK if language == "uk" else CHAT


#: The same inside the agent's sentence about an image it could not make.
WHY_NO_IMAGE = "this server has no working AI key for images, which its administrator sets up"
