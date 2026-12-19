"""Whose key the AI of a copy runs on: its own, else the owner's Postory Cloud account."""

import json

import httpx
import pytest

from app.agents import llm_routes
from app.config import settings
from app.models.install_owner import InstallOwner
from app.services import ai_access
from app.services.cloud_link import client
from app.services.cloud_link import link as links
from app.services.llm import client as llm
from app.services.videos import fal, generate
from tests.support.cloud_home import home  # noqa: F401  (fixture import)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

CLOUD_AI = "https://postory.io/api/copy/ai"


@pytest.fixture()
def owner(home, monkeypatch):  # noqa: F811
    """The linked user owns this copy, which takes no sign-ups, and the server has no AI key of its own."""
    monkeypatch.setattr(ai_access, "CLOUD", False)
    monkeypatch.setattr(client, "Cloud", home.cloud)
    for name in ("openrouter_api_key", "fal_key", "exa_ai_api_key"):
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "registration_enabled", False)
    home.db.query(InstallOwner).delete()
    home.db.add(InstallOwner(id=1, user_id=home.user.id))
    home.db.commit()
    yield home
    home.db.rollback()
    home.db.query(InstallOwner).delete()
    home.db.commit()


def test_the_owners_link_gives_every_ai_service_until_it_is_switched_off(owner):
    assert ai_access.openrouter() is None
    ai_access.renew(owner.db)
    assert ai_access.openrouter() == ai_access.Access("pass-1", f"{CLOUD_AI}/v1", cloud=True)
    assert ai_access.exa() == ai_access.Access("pass-1", f"{CLOUD_AI}/exa", cloud=True)
    assert ai_access.fal() == ai_access.Access("pass-1", f"{CLOUD_AI}/fal/queue", cloud=True)
    assert ai_access.through_cloud("fal") and ai_access.through_cloud("openrouter")

    ai_access.renew(owner.db)  # within the hour nothing is asked
    assert owner.cloud.passes == 1

    links.choose(owner.db, owner.user, use_ai=False)
    assert ai_access.openrouter() is None
    links.choose(owner.db, owner.user, use_ai=True)
    assert ai_access.openrouter().key == "pass-2"
    links.disconnect(owner.db, owner.user)
    assert ai_access.openrouter() is None


def test_an_own_key_comes_first_each_service_on_its_own(owner, monkeypatch):
    ai_access.renew(owner.db)
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-own")
    assert ai_access.openrouter() == ai_access.Access("sk-own", settings.openrouter_base_url.rstrip("/"))
    assert ai_access.exa().cloud
    monkeypatch.setattr(settings, "fal_key", "fal-own")
    assert ai_access.fal() == ai_access.Access("fal-own", "https://queue.fal.run")


def test_another_users_link_pays_for_nobody(owner):
    owner.db.query(InstallOwner).delete()
    owner.db.commit()
    ai_access.renew(owner.db)
    assert ai_access.openrouter() is None and owner.cloud.passes == 0


def test_open_sign_up_stops_the_cloud_ai_until_it_is_closed(owner, monkeypatch):
    ai_access.renew(owner.db)
    monkeypatch.setattr(settings, "registration_enabled", True)
    ai_access.renew(owner.db)
    assert ai_access.openrouter() is None
    assert links.view(owner.db, owner.user)["open_registration"] is True
    monkeypatch.setattr(settings, "registration_enabled", False)
    ai_access.renew(owner.db, now=True)
    assert ai_access.openrouter().cloud


def test_open_sign_up_stops_a_pass_already_held_before_the_clock_comes(owner, monkeypatch):
    ai_access.renew(owner.db)
    monkeypatch.setattr(settings, "registration_enabled", True)
    assert ai_access.openrouter() is None  # no renew between: the pass in Redis is not used


def test_a_pass_made_for_another_owner_or_link_is_never_used(owner):
    from app.services.task_redis import get_redis

    ai_access.renew(owner.db)
    held = json.loads(get_redis().get(ai_access._PASS))
    get_redis().set(ai_access._PASS, json.dumps({**held, "whose": "the-former-owners"}))
    ai_access.renew(owner.db)  # within the hour, yet not this owner's
    assert ai_access.openrouter() is None
    ai_access.renew(owner.db, now=True)
    assert ai_access.openrouter().key == "pass-2"


def test_a_hand_over_ends_the_pass_in_every_process_at_once(owner):
    from app.services.task_redis import get_redis

    ai_access.renew(owner.db)
    assert ai_access.openrouter() is not None
    get_redis().delete(ai_access._PASS)  # another process's drop(): this one's memory is not cleared
    assert ai_access.openrouter() is None


def test_a_file_goes_up_only_on_its_owners_pass(owner, tmp_path):
    from app.services.task_redis import get_redis

    ai_access.renew(owner.db)
    held = json.loads(get_redis().get(ai_access._PASS))
    get_redis().set(ai_access._PASS, json.dumps({**held, "whose": "the-former-owners"}))
    with pytest.raises(LookupError):
        ai_access.cloud_file(_clip(tmp_path), "video/mp4", "clip.mp4")
    assert not [c for c in owner.cloud.calls if c[0] == "send_file"]


def test_a_renewal_under_way_when_the_owner_changes_writes_nothing(owner, monkeypatch):
    cloud = client.Cloud

    class Slow:
        def __init__(self, *args):
            self.inner = cloud(*args)

        def call(self, *args, **kwargs):
            answer = self.inner.call(*args, **kwargs)
            ai_access.drop()  # the owner is handed over while the cloud answers
            return answer

    monkeypatch.setattr(client, "Cloud", Slow)
    ai_access.renew(owner.db, now=True)
    assert ai_access.openrouter() is None
    monkeypatch.setattr(client, "Cloud", cloud)
    ai_access.renew(owner.db, now=True)
    assert ai_access.openrouter() is not None


def test_a_refused_key_ends_the_pass_and_an_unreachable_cloud_does_not(owner):
    ai_access.renew(owner.db)
    owner.cloud.down = True
    ai_access.renew(owner.db, now=True)
    assert ai_access.openrouter().key == "pass-1"
    owner.cloud.down, owner.cloud.key_stopped = False, True
    ai_access.renew(owner.db, now=True)
    assert ai_access.openrouter() is None


async def test_the_calls_go_there_with_the_pass(owner, monkeypatch):
    ai_access.renew(owner.db)
    route = llm_routes._dev_route(llm_routes._Route(
        llm_routes.LiteLlm("openrouter/openai/gpt-6-luna", extra_body={"reasoning": {"effort": "low"}}),
        "openrouter/openai/gpt-6-luna"))
    assert route.llm._additional_args["api_base"] == f"{CLOUD_AI}/v1"
    assert route.llm._additional_args["api_key"] == "pass-1"
    assert route.llm._additional_args["extra_body"] == {"reasoning": {"effort": "low"}}

    one = llm.LLMClient()
    first = one._openrouter_client()
    assert (first._api_key, first._base_url) == ("pass-1", f"{CLOUD_AI}/v1") and one._openrouter_client() is first
    ai_access.renew(owner.db, now=True)
    assert one._openrouter_client()._api_key == "pass-2"

    sent = []

    def answer(request):
        sent.append(request)
        return httpx.Response(200, json={"id": "job-1", "request_id": "r-1"})

    with httpx.Client(transport=httpx.MockTransport(answer)) as http:
        generate.submit({"model": "bytedance/seedance-3"}, client=http)
        fal.submit("fal-ai/bytedance-upscaler/upscale/video", {"video_url": "https://x"}, client=http)
    assert [str(r.url) for r in sent] == [
        f"{CLOUD_AI}/v1/videos", f"{CLOUD_AI}/fal/queue/fal-ai/bytedance-upscaler/upscale/video"]
    assert [r.headers["authorization"] for r in sent] == ["Bearer pass-2", "Key pass-2"]
    assert json.loads(sent[1].content) == {"video_url": "https://x"}


def _clip(tmp_path, data=b"MP4-BYTES"):
    path = tmp_path / "clip.mp4"
    path.write_bytes(data)
    return str(path)


def test_through_the_cloud_every_file_for_the_ai_goes_up_there_once(owner, tmp_path):
    from app.services import r2_storage
    from app.services.videos import references

    ai_access.renew(owner.db)
    path = _clip(tmp_path)
    url = references.hosted(path, "video/mp4", "fal", "AI input - part 1.mp4")
    assert url.startswith("https://files.cloud/files/") and url.endswith("?signed")
    assert ("send_file", "AI input - part 1.mp4") in owner.cloud.calls
    # Its own storage answers https here, yet the cloud reads only its own addresses: the file goes there too.
    with open(path, "rb") as fh:
        r2_storage.upload_fileobj("u/library/clip.mp4", fh, "video/mp4")
    source = references.Source("u/library/clip.mp4", 5.0, "video", "video/mp4", "clip.mp4")
    again = references.public_url(source, "openrouter")
    assert again == url  # the same bytes: the cloud's file, not a second one
    assert references.staged_url(owner.user.id, path, "fal") == url
    assert len([c for c in owner.cloud.calls if c[0] == "send_file"]) == 3
    assert len(owner.cloud.files) == 1


def test_with_its_own_keys_a_copy_sends_its_own_addresses(owner, monkeypatch, tmp_path):
    from app.services import r2_storage
    from app.services.videos import references

    ai_access.renew(owner.db)
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-own")
    monkeypatch.setattr(settings, "fal_key", "fal-own")
    with open(_clip(tmp_path), "rb") as fh:
        r2_storage.upload_fileobj("u/library/clip.mp4", fh, "video/mp4")
    source = references.Source("u/library/clip.mp4", 5.0, "video", "video/mp4", "clip.mp4")
    for provider in ("openrouter", "fal"):
        assert "u/library/clip.mp4" in references.public_url(source, provider)
    assert not [c for c in owner.cloud.calls if c[0] == "send_file"]


def test_fal_storage_takes_only_this_servers_own_key(owner, tmp_path):
    from app.services.videos import references

    ai_access.renew(owner.db)  # a cloud pass, no fal key here
    with pytest.raises(generate.VideoFailure) as no:
        fal.upload(_clip(tmp_path), "video/mp4")
    assert no.value.code == "provider_unavailable"
    # Without a link there is nowhere else to put it.
    links.disconnect(owner.db, owner.user)
    with pytest.raises(generate.VideoFailure) as no:
        references.hosted(_clip(tmp_path), "video/mp4", "fal")
    assert no.value.code == "provider_unavailable"


def test_a_file_the_cloud_refuses_is_a_failure_the_video_names(owner, monkeypatch, tmp_path):
    from app.services.videos import references

    ai_access.renew(owner.db)

    def too_big(about, body):
        raise client.Refused(413, "http_413", "File too large")

    monkeypatch.setattr(owner.cloud, "send_file", too_big)
    with pytest.raises(generate.VideoFailure) as no:
        references.hosted(_clip(tmp_path), "video/mp4", "openrouter")
    assert no.value.code == "video_too_large"


def test_the_address_of_a_file_for_the_ai_waits_as_long_as_a_file(monkeypatch):
    waited = []

    def http_client(**kwargs):
        waited.append(kwargs["timeout"])
        return httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"url": f"https://files.cloud{request.url.path}?signed"})))

    monkeypatch.setattr(client, "http_client", http_client)
    url = client.Cloud("https://cloud.test", "key").file_url("f-1")
    assert url == "https://files.cloud/api/copy/files/f-1/url?signed"
    assert waited == [client.FILE_TIMEOUT]
