"""The refusal a paid outside read gives when its budget is spent for now (``AtCapacity``): raised by
``x_read_capacity`` and caught by X data, the agent's account tools and the MCP import tools."""


class GuardError(Exception):
    """Base for guard rejections. Carries the HTTP shape the route returns."""

    status_code = 429
    code = "guard_error"

    def __init__(self, message: str, **extra) -> None:
        self.message = message
        self.extra = extra
        super().__init__(message)

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


class AtCapacity(GuardError):
    """The provider's read budget is spent until it resets."""

    status_code = 503
    code = "at_capacity"
