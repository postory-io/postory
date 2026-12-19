"""The open edition sells nothing, so its public API document and its MCP tools name no money: a text that does
is written with ``edition_doc``'s ``[$…$]`` slots or ``edition_text.sold``, read for the edition at its source. The
cloud keeps every word (its committed documents and the tool manifest golden hold that)."""

from __future__ import annotations

import re

import pytest

from app.edition_doc import sold_doc, sold_docs
from app.edition_text import SELLS

#: Money words a reader of the open edition must not meet in prose (a backticked field name is a name, not prose).
MONEY = re.compile(
    r"\b(credits?|credit_limit|buy_url|buys?|plans?|trial|upgrades?|prices?|priced|pricing|charged?|charges|"
    r"paid|costs?|balance|top[- ]?ups?)\b",
    re.I,
)
#: X's own paid tier (Premium), not ours.
NOT_OURS = ("with a paid tier unread",)


def _prose(text: str) -> str:
    text = re.sub(r"`[^`]*`", "", text)
    for phrase in NOT_OURS:
        text = text.replace(phrase, "")
    return text


def _texts(node, path: str = ""):
    """Every description and summary under ``node``, with where it is."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("description", "summary", "instructions") and isinstance(value, str):
                yield f"{path}/{key}", value
            else:
                yield from _texts(value, f"{path}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _texts(value, f"{path}[{i}]")


def test_a_slot_reads_for_the_edition():
    text = "Answers `status`[$, `price_credits`$] and [$a price|a quote$]."
    want = "Answers `status`, `price_credits` and a price." if SELLS else "Answers `status` and a quote."
    assert sold_doc(text) == want
    assert sold_doc(None) is None and sold_doc("no slot") == "no slot"

    @sold_docs
    class Model:
        """What it [$costs|holds$]."""

    assert Model.__doc__ == ("What it costs." if SELLS else "What it holds.")


@pytest.mark.skipif(SELLS, reason="the cloud names its prices")
def test_the_open_api_document_names_no_money(fastapi_app):
    from app.api.routes.v1 import public_openapi

    doc = public_openapi(fastapi_app)
    found = [f"{where}: {text[:160]}" for where, text in _texts(doc) if MONEY.search(_prose(text))]
    assert not found, "\n".join(found)
    assert not [code for path in doc["paths"].values() for op in path.values()
                if isinstance(op, dict) for code in op.get("responses", {}) if code == "402"]
    schemas = doc["components"]["schemas"]
    assert not {"CreditsOutlook", "HeldForCredits"} & set(schemas)
    assert not [name for name, schema in schemas.items()
                if {"buy_url", "balance_credits", "credits_outlook", "held_for_credits"} & set(schema.get("properties", {}))]
    # No input sets a limit in credits: nothing is charged here (``mcp.errors.SOLD_PARAMS``).
    assert not [f"{name}.{prop}" for name, schema in schemas.items() if name.endswith("Body")
                for prop in schema.get("properties", {}) if "credit" in prop]
    assert not {"max_credits", "credits_allowed"} & {
        prop for name in ("GeneratePostBody", "GenerationAnswer") for prop in schemas[name]["properties"]}


@pytest.mark.skipif(SELLS, reason="the cloud names its prices")
async def test_the_open_mcp_tools_name_no_money():
    from app.mcp.server import mcp

    found = [f"instructions: {mcp.instructions[:160]}"] if MONEY.search(_prose(mcp.instructions or "")) else []
    for tool in await mcp.list_tools():
        wire = (tool.to_mcp_tool() if hasattr(tool, "to_mcp_tool") else tool).model_dump(
            mode="json", exclude_none=True, by_alias=True,
        )
        texts = [("description", wire.get("description") or ""), ("title", wire.get("title") or "")]
        texts += list(_texts(wire.get("inputSchema", {}), "inputSchema"))
        found += [f"{tool.name} {where}: {text[:160]}" for where, text in texts if MONEY.search(_prose(text))]
        # No input sets a limit in credits (``mcp.errors.SOLD_PARAMS``).
        found += [f"{tool.name} input {prop}" for prop in wire.get("inputSchema", {}).get("properties", {})
                  if "credit" in prop]
    assert not found, "\n".join(found)
