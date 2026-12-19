"""The choices of an account connected on Postory Cloud (a Pinterest board): the cloud reads and makes
them, its token being there."""

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.models.sync import CloudLink
from app.services.coded_http_error import CodedHTTPException

from .client import Cloud, Refused, Unreachable


def _call(connection: SocialConnection, method: str, field: str, **kwargs) -> dict:
    with SessionLocal() as db:
        link = db.get(CloudLink, connection.user_id)
        cloud = Cloud(link.url, link.key) if link else None
    if cloud is None:
        raise CodedHTTPException(409, "This copy is not linked to Postory Cloud.", code="cloud_not_linked")
    try:
        return cloud.call(method, f"/accounts/{connection.id}/choices/{field}", **kwargs)
    except Unreachable as no:
        raise CodedHTTPException(503, "Postory Cloud could not be reached. Try again.", code=no.code) from no
    except Refused as no:
        # A 401 here is the key's, never the account's sign-in.
        raise CodedHTTPException(409 if no.status == 401 else no.status, no.message, code=no.code) from no


def read(connection: SocialConnection, field: str) -> list[dict]:
    return _call(connection, "GET", field)["options"]


def create(connection: SocialConnection, field: str, label: str) -> dict:
    return _call(connection, "POST", field, json={"label": label})["choice"]


__all__ = ["create", "read"]
