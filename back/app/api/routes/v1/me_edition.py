"""What an edition adds to ``/api/v1/me``: nothing here."""

from fastapi import APIRouter

from app.api.routes.v1.me_models import MeBase

router = APIRouter()


class MeAnswer(MeBase):
    pass
