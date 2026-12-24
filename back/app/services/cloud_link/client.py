"""The calls this copy makes to ``/api/copy`` on Postory Cloud."""

import os
import tempfile
from typing import IO, Callable, Optional

from urllib.parse import urlsplit

import httpx

#: One file's bytes may take long; a question may not.
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
FILE_TIMEOUT = httpx.Timeout(300.0, connect=10.0)
CHUNK = 1024 * 1024
#: So much of a file comes between two looks at what else is due.
STRETCH = 16 * CHUNK
#: The largest file a copy takes from the cloud (a long clip is a few GB).
MAX_FILE = 8 * 1024 ** 3

#: Codes the key itself earns: nothing works until the user acts.
KEY_REFUSED = "cloud_key_refused"
UNREACHABLE = "cloud_unreachable"
#: A 429 that only asks to slow down: every call waits, and the same one is made again.
TOO_FAST = ("rate_limited", "http_429")


class Unreachable(Exception):
    """No usable answer: the same call is made again later."""

    code = UNREACHABLE


class Refused(Exception):
    """The cloud said no."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


#: A file's bytes could not be moved to or from storage. Only that record waits and is tried again later:
#: the storage is another host than the cloud, and one file it cannot serve stops nothing else.
FILE_STUCK = "sync_file_stuck"


def _file_stuck(why: str) -> Refused:
    return Refused(503, FILE_STUCK, f"A file could not be moved between this copy and Postory Cloud ({why}).")


def http_client(**kwargs) -> httpx.Client:
    return httpx.Client(**kwargs)


def _refusal(answer: httpx.Response) -> Refused:
    try:
        body = answer.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    detail = body.get("detail")
    if isinstance(detail, dict):
        body = {**detail, **{k: v for k, v in body.items() if k != "detail"}}
        detail = detail.get("message")
    code = KEY_REFUSED if answer.status_code == 401 else str(body.get("code") or f"http_{answer.status_code}")
    return Refused(answer.status_code, code, str(
        body.get("message") or body.get("upgrade_message") or detail or "Postory Cloud refused this."))


#: Cloud addresses on this machine: the key never leaves it, so plain http is safe there.
THIS_MACHINE = ("localhost", "127.0.0.1", "::1", "host.docker.internal")


class Cloud:
    def __init__(self, url: str, key: str):
        self.base, self.key = url.rstrip("/") + "/api/copy", key
        self.origin = _origin(url)
        self.on_this_machine = urlsplit(url).hostname in THIS_MACHINE

    def _storage(self, url: str) -> str:
        """A file address the cloud named: its own, or public storage over https, never this server's network."""
        from app.utils.url_safety import assert_safe_url

        # A cloud on this machine (one run beside its copy, as a developer does) names its own storage there too.
        if _origin(url) != self.origin and not self.on_this_machine:
            if urlsplit(url).scheme != "https":
                raise _file_stuck("not an https address")
            try:
                assert_safe_url(url)
            except ValueError as exc:
                raise _file_stuck("not a public address") from exc
        return url

    def call(self, method: str, path: str, *, json=None, params=None, timeout: httpx.Timeout = TIMEOUT) -> dict:
        try:
            with http_client(timeout=timeout) as client:
                answer = client.request(
                    method, self.base + path, json=json, params=params,
                    headers={"Authorization": f"Bearer {self.key}"},
                )
        except httpx.HTTPError as exc:
            raise Unreachable(type(exc).__name__) from exc
        if answer.status_code >= 500:
            raise Unreachable(f"http {answer.status_code}")
        if answer.status_code >= 400:
            no = _refusal(answer)
            if no.status == 429 and no.code in TOO_FAST:
                raise Unreachable("http 429")
            raise no  # a 429 with a code of its own (a full library, a day's uploads) is about that record alone
        if answer.status_code == 204:
            return {}
        try:
            return answer.json()
        except ValueError as exc:  # a web page: this address is not Postory's
            raise Refused(answer.status_code, "cloud_not_postory", "This address is not Postory Cloud.") from exc

    def push(self, change: dict) -> dict:
        return self.call("POST", "/push", json={"changes": [change]})["results"][0]

    def changes(self, cursor: Optional[str]) -> dict:
        return self.call("GET", "/changes", params={"cursor": cursor} if cursor else None)

    # Files -------------------------------------------------------------------
    def file_url(self, file_id: str) -> str:
        """The short-lived address the cloud's AI reads for a file the account holds. The cloud may first check
        the stored file, so this waits as long as a file's bytes may."""
        return self.call("POST", f"/files/{file_id}/url", timeout=FILE_TIMEOUT)["url"]

    def send_file(self, about: dict, body: IO[bytes], between: Callable[[], None] = lambda: None) -> dict:
        """Put one file into the account's library: its document there. ``between`` runs between the parts of a
        large one, so a post due now does not wait for all of it."""
        started = self.call("POST", "/files", json=about)
        if started.get("doc"):
            return started["doc"]
        try:
            with http_client(timeout=FILE_TIMEOUT) as client:
                if started.get("multipart"):
                    self._send_parts(client, started["id"], body, between)
                else:
                    body.seek(0)
                    sent = client.put(
                        self._storage(started["upload_url"]), content=_chunks(body, about["size"]),
                        headers={"Content-Type": about["mime"], "Content-Length": str(about["size"])},
                    )
                    sent.raise_for_status()
        except httpx.HTTPError as exc:
            raise _file_stuck("upload") from exc
        return self.call("POST", f"/files/{started['id']}/confirm")["doc"]

    def _send_parts(self, client: httpx.Client, file_id: str, body: IO[bytes], between: Callable[[], None]) -> None:
        plan = self.call("GET", f"/files/{file_id}/parts")
        size = body.seek(0, os.SEEK_END)
        for number, url in plan["upload_urls"].items():
            between()
            start = (int(number) - 1) * plan["part_size"]
            length = min(plan["part_size"], size - start)
            body.seek(start)
            client.put(
                self._storage(url), content=_chunks(body, length), headers={"Content-Length": str(length)},
            ).raise_for_status()

    def fetch_file(self, url: str, size: Optional[int], between: Callable[[], None] = lambda: None) -> IO[bytes]:
        """A file of the account's library, spooled. The caller closes it. ``between``: as in :meth:`send_file`."""
        url = self._storage(url)
        most = min(size, MAX_FILE) if size else MAX_FILE
        held = tempfile.SpooledTemporaryFile(max_size=8 * CHUNK)
        try:
            with http_client(timeout=FILE_TIMEOUT, follow_redirects=False) as client, \
                    client.stream("GET", url) as answer:
                if answer.status_code in (403, 404, 410):
                    raise Refused(410, "sync_file_gone", "This file is no longer in Postory Cloud.")
                answer.raise_for_status()
                for chunk in answer.iter_bytes(CHUNK):
                    if held.tell() + len(chunk) > most:
                        raise _file_stuck("it is larger than it says")
                    held.write(chunk)
                    if held.tell() // STRETCH > (held.tell() - len(chunk)) // STRETCH:
                        between()
        except httpx.HTTPError as exc:
            held.close()
            raise _file_stuck("download") from exc
        except BaseException:
            held.close()
            raise
        if size and held.tell() != size:
            held.close()
            raise _file_stuck("it came short")
        held.seek(0, os.SEEK_SET)
        return held


def _chunks(body: IO[bytes], size: int):
    left = size
    while left > 0:
        chunk = body.read(min(CHUNK, left))
        if not chunk:
            raise httpx.WriteError("the file is shorter than its size")
        left -= len(chunk)
        yield chunk


def _origin(url: str) -> tuple:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port
