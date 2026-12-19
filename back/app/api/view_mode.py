"""Routes a lapsed account may not use: the open edition has no such accounts."""

from fastapi import Request

from app.models.user import User


async def enforce(request: Request, user: User) -> None:
    return None
