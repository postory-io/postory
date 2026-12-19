"""A retired model or upscaler id passes the request type (so the service answers ``model_retired`` with its
replacement) but is never advertised in the schema's enum (REST v1 answered ``validation_failed``)."""

from pydantic import TypeAdapter

from app.mcp.tools_videos import Upscaler, VideoModelId
from app.services.videos.catalog.registry import GENERATORS, RETIRED, UPSCALERS


def test_retired_models_validate_but_are_not_advertised():
    gone = [k for k, (_n, stand) in RETIRED.items() if stand in GENERATORS]
    assert gone
    adapter = TypeAdapter(VideoModelId)
    for model_id in gone:
        assert adapter.validate_python(model_id) == model_id
        assert model_id not in adapter.json_schema()["enum"]


def test_retired_upscaler_keys_validate_but_are_not_advertised():
    adapter = TypeAdapter(Upscaler)
    gone = [k for k, (_n, stand) in RETIRED.items() if stand not in GENERATORS and "/" not in k]
    assert gone
    for key in gone:
        assert adapter.validate_python(key) == key
    assert adapter.json_schema()["enum"] == list(UPSCALERS)
