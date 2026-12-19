"""Request fields shared by the three X tools: an owned connection OR a public handle."""

from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

# X's own handle constraint; a leading "@" is tolerated and stripped.
X_HANDLE_PATTERN = r"^@?[A-Za-z0-9_]{1,15}$"


class XTargetFields(BaseModel):
    """Exactly one of ``connection_id`` / ``handle``.

    ``handle`` is X-only by construction — there is no platform field, and a
    handle that matches one of the caller's own X connections runs as that
    connection (see ``services.x_target``).
    """

    connection_id: Optional[UUID] = None
    handle: Optional[str] = Field(default=None, pattern=X_HANDLE_PATTERN)

    @field_validator("handle", mode="before")
    @classmethod
    def _strip_handle(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def _exactly_one_target(self):
        if (self.connection_id is None) == (self.handle is None):
            raise ValueError("Provide exactly one of connection_id or handle")
        if self.handle is not None:
            self.handle = self.handle.lstrip("@")
        return self
