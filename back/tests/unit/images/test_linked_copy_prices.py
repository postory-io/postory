"""A copy whose AI goes through Postory Cloud shows the price the cloud gives, read off the price sheet on its AI pass:
the very number the cloud shows and holds for the same picture or clip, and never the rate behind it. On its own keys
everything is free; a sheet with no row for a card prices it at nothing rather than breaking."""
import importlib.util
import json
from decimal import Decimal

import pytest

from app.config import settings
from app.edition import CLOUD, CORE_DIR
from app.services import ai_access, ai_price_sheet
from app.services.images import models as image_models
from app.services.videos import change, upscale
from app.services.videos import models as video_models


def _core():
    """The open edition's own module, whichever edition runs the tests."""
    spec = importlib.util.spec_from_file_location("core_ai_prices", CORE_DIR / "services/ai_prices.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


core = _core()


@pytest.fixture()
def link(monkeypatch):
    """This server holds Postory Cloud's AI pass (no key of its own) with ``sheet`` on it."""
    def held(sheet):
        given = {"token": "t", "url": "https://cloud.example/api/copy/ai", "expires_at": 9e12, "prices": sheet}
        monkeypatch.setattr(ai_access, "_pass", lambda: given)
        monkeypatch.setattr(settings, "openrouter_api_key", "")
        monkeypatch.setattr(settings, "fal_key", "")
    return held


def _every_price() -> list:
    """Every price the menus, the chat and the tools show: each picture tier with and without photos, each clip
    a card takes at its first two lengths, an upscale and a change."""
    found = []
    for card in ai_price_sheet.cards():
        if isinstance(card, image_models.ImageModel):
            found += [card.tier_price(r, refs) for r in card.resolutions for refs in (0, 1)]
        elif isinstance(card, video_models.Upscaler):
            found.append(upscale.price_credits(card, 480, 854, 10))
        elif isinstance(card, video_models.Changer):
            found.append(change.price_credits(card, 7))
        else:
            for resolution in card.resolutions:
                for seconds in card.durations[:2]:
                    for sound in (True, False):
                        for photos in (0, 1):
                            try:
                                found.append(video_models.price_credits(
                                    card, resolution=resolution, aspect=card.aspects[0], seconds=seconds, sound=sound,
                                    photos=photos))
                            except ValueError:  # a choice the card does not take
                                found.append(None)
    return found


@pytest.mark.skipif(not CLOUD, reason="the cloud's own prices")
def test_every_price_a_linked_copy_shows_is_the_clouds_own(link, monkeypatch):
    from app.services import ai_prices as cloud

    theirs = _every_price()
    link(cloud.sheet())
    for module in (image_models, video_models, upscale, change):
        monkeypatch.setattr(module, "ai_prices", core)
    mine = _every_price()
    assert mine == theirs and sum(p or 0 for p in mine) > 0


@pytest.mark.skipif(not CLOUD, reason="the cloud's own prices")
def test_the_sheet_names_prices_never_a_rate_to_work_them_out(link):
    from app.services import ai_prices as cloud

    sheet = cloud.sheet()
    assert "markup" not in json.dumps(sheet).lower()
    assert set(sheet) == {ai_price_sheet.key(card) for card in ai_price_sheet.cards()}
    link(sheet)
    changer = next(c for c in ai_price_sheet.cards() if isinstance(c, video_models.Changer) and c.provider == "fal")
    # fal names no cost: a linked copy reads its job's cost at the cloud's price, so its receipt is the cloud's charge.
    assert core.rate(changer) * 10 * core.CREDITS_PER_USD == Decimal(sheet[ai_price_sheet.key(changer)]["rate"]) * 10


def test_on_its_own_keys_nothing_is_priced(monkeypatch):
    monkeypatch.setattr(ai_access, "_pass", lambda: None)
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-own")
    monkeypatch.setattr(settings, "fal_key", "fal-own")
    for card in ai_price_sheet.cards():
        assert core.price(card, lambda c: Decimal(5)) == 0
    assert core.charged(Decimal("0.05")) == 0


def test_a_pass_with_no_row_for_a_card_prices_it_at_nothing(link):
    card = image_models.API_IMAGE_MODELS[image_models.DEFAULT_MODEL]
    link({})
    assert core.price(card, lambda c: c.max_provider_usd) == 0
    link({ai_price_sheet.key(card): {"tier:2K": "3"}})  # a row short of a price
    assert core.price(card, lambda c: c.max_provider_usd) == 0
    link(None)
    assert core.price(card, lambda c: c.max_provider_usd) == 0


def test_a_linked_copys_card_is_priced_off_its_row(link):
    card = image_models.API_IMAGE_MODELS[image_models.DEFAULT_MODEL]
    row = {name: "2.4" for name in ai_price_sheet.names(card)}
    link({ai_price_sheet.key(card): row})
    assert core.price(card, lambda c: c.resolution_or_default(None).max_provider_usd) == 3
    # What the cloud charged comes back as the answer's cost in dollars.
    assert core.charged(Decimal("0.02")) == 2
