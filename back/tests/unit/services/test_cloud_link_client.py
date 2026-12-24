"""A copy moves files only where its cloud may name: its own address, or public storage over https."""

import pytest

from app.services.cloud_link.client import FILE_STUCK, Cloud, Refused, Unreachable


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/",
    "http://storage.example.com/file",
    "https://127.0.0.1/file",
    "https://10.0.0.5/file",
    "file:///etc/passwd",
])
def test_a_file_address_inside_this_network_or_in_clear_is_refused(url):
    with pytest.raises(Refused) as no:
        Cloud("https://cloud.example.com", "pst_x")._storage(url)
    assert no.value.code == FILE_STUCK


def test_the_clouds_own_address_and_public_https_storage_pass(monkeypatch):
    monkeypatch.setattr("app.utils.url_safety.assert_safe_url", lambda url: None)
    cloud = Cloud("http://host.docker.internal:5571", "pst_x")
    assert cloud._storage("http://host.docker.internal:5571/media/a.png")
    assert cloud._storage("https://media.example.com/a.png")


def test_a_cloud_on_this_machine_may_name_its_storage_there_too():
    cloud = Cloud("http://host.docker.internal:5571", "pst_x")
    assert cloud._storage("http://minio.dev.localhost:9100/postory-media/a.png")


@pytest.mark.parametrize("url, code", [
    ("http://postory.io", "cloud_url_in_clear"),
    ("http://localhost.example.com", "cloud_url_in_clear"),
    ("http://192.168.1.5:5571", "cloud_url_in_clear"),
    ("ftp://localhost", "cloud_url_in_clear"),
    ("https://postory.io", None),
    ("http://localhost:5571", None),
    ("http://host.docker.internal:5571", None),
    ("http://[::1]:5571", None),
])
def test_the_key_goes_over_plain_http_only_inside_this_machine(url, code):
    from app.services.cloud_link import link
    from app.services.coded_http_error import CodedHTTPException

    if code is None:
        link._refuse_in_clear(url)
        return
    with pytest.raises(CodedHTTPException) as no:
        link._refuse_in_clear(url)
    assert no.value.code == code


def test_an_address_with_no_copy_api_is_told_as_not_postory_cloud(monkeypatch):
    from app.services.cloud_link import link
    from app.services.coded_http_error import CodedHTTPException

    def no_route(self, *a, **kw):
        raise Refused(404, "http_404", "Not Found")

    monkeypatch.setattr(link.Cloud, "call", no_route)
    with pytest.raises(CodedHTTPException) as no:
        link._hello("https://cloud.example.com", "pst_x")
    assert no.value.code == "cloud_not_postory"


def _answers(monkeypatch, status, body):
    import httpx

    from app.services.cloud_link import client

    monkeypatch.setattr(client, "http_client", lambda **kw: httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(status, json=body)), **kw))
    return Cloud("https://cloud.example.com", "pst_x")


@pytest.mark.parametrize("body", [{"detail": "Slow down", "code": "rate_limited"}, {"detail": "Slow down"}])
def test_asked_to_slow_down_every_call_waits(monkeypatch, body):
    with pytest.raises(Unreachable):
        _answers(monkeypatch, 429, body).call("POST", "/files")


def test_a_full_library_is_about_that_file_alone(monkeypatch):
    detail = {"code": "media_library_full", "upgrade_message": "Your media library is full."}
    with pytest.raises(Refused) as no:
        _answers(monkeypatch, 429, {"detail": detail}).call("POST", "/files")
    assert (no.value.status, no.value.code, no.value.message) == (429, "media_library_full", "Your media library is full.")
