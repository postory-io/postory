"""An analytics event of a refusal for want of credits: never here."""


def capture_credit_spend_refused(request, exc: Exception) -> None:
    return None
