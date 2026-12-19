"""Opens and clicks of the service letters: not tracked in the open edition.

Every sender takes ``None`` for "this letter is not tracked".
"""


def begin_auth_tracking(**_letter) -> None:
    return None


def begin_transactional_tracking(**_letter) -> None:
    return None


def finish_transactional_tracking(tracking, *, sent: bool) -> None:
    return None
