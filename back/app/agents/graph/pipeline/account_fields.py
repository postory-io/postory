"""The planner fields for "both accounts" / "all my accounts", shared by the
manage (save to drafts) and schedule planners' ops. The planner reads the words into these
fields; code (``op_accounts.every_account_pick``) puts the post on the user's connected
accounts, or asks which ones when ``account_count`` is fewer than they have."""

from typing import Optional

from pydantic import BaseModel, Field, field_validator


class EveryAccountFields(BaseModel):
    every_account: bool = Field(
        default=False,
        description="True when the user asks for the post on EVERY one of their accounts: 'both accounts', "
        "'all my accounts', 'every account', 'на обидва акаунти' (all their connected accounts), or 'both my "
        "Threads accounts' (all on the named network). accounts_quote holds those words; code finds the accounts.",
    )
    account_count: Optional[int] = Field(
        default=None,
        description="With every_account: the number of accounts the words fix ('both' / 'обидва' = 2, 'all "
        "three' = 3); null for 'all' / 'every'.",
    )

    @field_validator("account_count", mode="before")
    @classmethod
    def _clean_count(cls, v: object) -> Optional[int]:
        try:
            value = int(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        return value if value >= 1 else None
