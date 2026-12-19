"""The network registry for the composer, Studio and API clients."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.networks import NetworksResponse
from app.services.networks.catalog import networks_catalog

router = APIRouter(prefix="/networks", tags=["Networks"])


@router.get("", response_model=NetworksResponse)
def list_networks(
    current_user: Annotated[User, Depends(get_current_user)],
) -> NetworksResponse:
    """Every network's text limits (with X's Premium tier), media rules,
    capabilities and per-account settings JSON Schema. An account's own limits
    and capability states ride on its connector (``text_limits``, ``media_item_limit``, ``capability_states``).
    A network in preview is listed only for an admin or app reviewer.

    Signed in is enough — no verified email: the catalog is static
    rules, no account data, and every screen mounts it (a closed connect modal,
    the composer), so the active gate 401'd each visit of an unverified user."""
    return NetworksResponse.model_validate(networks_catalog(current_user))
