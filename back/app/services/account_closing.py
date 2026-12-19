"""What an edition does around a deleted account: nothing is sold here, so there is nothing to stop."""


class AccountNotClosable(Exception):
    """The account must stay for now; ``str(exc)`` is what its owner is told."""


def close(db, user) -> None:
    """Stop whatever would outlive the account. Raises ``AccountNotClosable`` to keep it."""


def closed(email: str, name: str, plan_name: str) -> None:
    """After the account is gone."""
