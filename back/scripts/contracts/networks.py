"""The ``networks`` extractor: the network registry as ``GET /api/networks`` serves it.

The frontend reads its limits, capabilities and settings schema from that
endpoint; this frozen copy is what its cross-stack suites check their fixture
and message descriptors against (parity of codes, not of prose).
"""

from __future__ import annotations

from typing import Any

from ._index import AppIndex
from ._resolver import LiteralResolver


def networks(index: AppIndex, resolver: LiteralResolver) -> dict[str, Any]:
    from app.schemas.networks import NetworksResponse
    from app.services.networks.catalog import networks_catalog

    # Through the response model, so the file is exactly the served body.
    return NetworksResponse.model_validate(networks_catalog()).model_dump(mode="json", exclude={"cloud_offer"})
