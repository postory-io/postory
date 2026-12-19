"""``list_networks``: the networks Postory posts to now,
for an automation's pickers (the n8n node) — the registry's public ones, in
its order, a preview network left out outside its users."""

from __future__ import annotations

from app.mcp import platform_rules_ops
from app.services.networks import registry


def test_lists_the_public_networks_in_the_registry_order():
    out = platform_rules_ops.list_networks(None)["networks"]
    ids = [n["network"] for n in out]
    assert set(ids) == set(registry.publish_platforms(None))
    assert ids[:3] == ["x", "threads", "bluesky"]
    preview = {p for p, prov in registry.PROVIDERS.items() if prov.release == "preview"}
    assert not preview & set(ids)


def test_each_network_carries_what_a_picker_needs():
    x = next(n for n in platform_rules_ops.list_networks(None)["networks"] if n["network"] == "x")
    assert x["label"] and x["text_limit"] == 280 and x["thread"] is True
    assert x["capabilities"]["thread"] == "available"
    linkedin = next(n for n in platform_rules_ops.list_networks(None)["networks"] if n["network"] == "linkedin")
    assert linkedin["thread"] is False
