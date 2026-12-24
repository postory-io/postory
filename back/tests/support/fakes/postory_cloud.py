"""Postory Cloud as a linked copy meets it: an account held in memory behind ``cloud_link.client.Cloud``.

It answers in the shapes the hosted edition's copies service answers in, and keeps its rules that a copy leans on:
revisions, ``stale``, a delivery queued once, a delivery gone for good. The real one is met end to end.
"""

import copy
import io
import time
import uuid
from datetime import datetime, timezone

from app.services.cloud_link.client import Refused, Unreachable
from app.services.sync import documents


def delivery(account, at, status="pending", **more):
    return {
        "id": str(uuid.uuid4()), "direct": False, "account": str(account), "status": status, "at": at,
        "published_at": None, "error": None, "code": None, "media_reason": None, "url": None, "platform_id": None,
        "platform_ids": [], "parts_out": 0, "cancel_requested": False, "confirmed": None, **more,
    }


class FakeCloud:
    def __init__(self):
        self.accounts, self.docs, self.gone, self.feed, self.calls = [], {}, {}, [], []
        self.files, self.tombstones = {}, set()
        self.stuck = set()  # file urls its storage does not serve
        self.down = self.lose_answers = False
        self.lose_pushes = 0  # this many pushes are done, their answers lost
        self.key_stopped = False
        self.refuses = {}  # a record's name or text: (code, message)
        self.refuses_deliveries, self.refuses_repeats = {}, None
        self.total, self.numbers = 0, {}
        self.passes = 0
        self.hellos = []  # what each ``POST /link`` said

    # What a test does there --------------------------------------------------
    def account(self, platform="threads", **more):
        row = {
            "id": str(uuid.uuid4()), "platform": platform, "platform_user_id": uuid.uuid4().hex, "username": "anna",
            "name": "Anna", "avatar": None, "linkedin_public_id": None, "verified_type": None,
            "subscription_type": None, "scopes": None, "reply_permission": None, "tz": None, "bio": None,
            "followers": 5, "problem": None, **more,
        }
        self.accounts.append(row)
        return row["id"]

    def put(self, kind, content, *, row_id=None, deliveries=None, status="draft", file=None):
        row_id = str(row_id or uuid.uuid4())
        was = self.docs.get((kind, row_id), {})
        doc = {"kind": kind, "id": row_id, "content": copy.deepcopy(content), "at": time.monotonic()}
        if kind == "post":
            doc.update(deliveries=deliveries if deliveries is not None else was.get("deliveries", []), status=status, whole=True)
        if kind == "media":
            doc["file"] = file or was["file"]
        self.docs[(kind, row_id)] = doc
        self.gone.pop((kind, row_id), None)
        self._note(kind, row_id)
        return row_id

    def drop(self, kind, row_id):
        if self.docs.pop((kind, str(row_id)), None):
            self.gone[(kind, str(row_id))] = time.monotonic()
            self._note(kind, str(row_id))

    def sent(self, post_id, url="https://threads.net/1"):
        """Every queued delivery of a post went out."""
        doc = self.docs[("post", str(post_id))]
        for row in doc["deliveries"]:
            if row["status"] in ("pending", "publishing"):
                row.update(status="published", url=url, platform_id="1", parts_out=1,
                           published_at=documents.moment(datetime.now(timezone.utc)))
        doc["status"] = "archived"
        self._note("post", str(post_id))

    def _note(self, kind, row_id):
        self.feed = [(k, i) for k, i in self.feed if (k, i) != (kind, row_id)] + [(kind, row_id)]
        self.total += 1
        self.numbers[(kind, row_id)] = self.total

    def doc(self, kind, row_id):
        held = self.docs.get((kind, str(row_id)))
        if held is None:
            return None
        doc = {k: copy.deepcopy(v) for k, v in held.items() if k != "at"}
        needs = [self.doc(k, i) for k, i in documents.named(kind, doc["content"])]
        return {**doc, "rev": documents.rev(doc["content"]), "age": time.monotonic() - held["at"],
                "needs": [n for n in needs if n]}

    def content(self, kind, row_id):
        return self.docs[(kind, str(row_id))]["content"]

    # What the copy calls -------------------------------------------------------
    def __call__(self, url, key):
        self.url, self.key = url, key
        return self

    def _asked(self, what):
        if self.down:
            raise Unreachable("down")
        if self.key_stopped:
            raise Refused(401, "cloud_key_refused", "This key was revoked.")
        self.calls.append(what)

    def _answer(self, value):
        if self.lose_answers:
            self.lose_answers = False
            raise Unreachable("the answer was lost")
        return value

    def about(self):
        return {"email": "anna@example.com", "name": "Anna", "access": "active", "plan": "pro", "credits": 10.0,
                "ai": {"text": True, "media": True}, "networks": ["threads", "x"]}

    def file_url(self, file_id):
        return self.call("POST", f"/files/{file_id}/url")["url"]

    def call(self, method, path, *, json=None, params=None, timeout=None):
        self._asked((method, path))
        if path == "/link" and json:
            self.hellos.append(json)
        if path == "/ai-token":
            self.passes += 1
            return {"token": f"pass-{self.passes}", "expires_at": int(time.time()) + 86400, "prices": {}}
        if path.startswith("/files/") and path.endswith("/url"):  # an address for the AI (copies/files)
            return {"url": f"https://files.cloud{path.removesuffix('/url')}?signed", "expires_at": int(time.time()) + 7200}
        return {} if method == "DELETE" else {"account": self.about(), "accounts": copy.deepcopy(self.accounts)}

    def changes(self, cursor):
        self._asked(("changes", cursor))
        after = int(cursor or 0)
        news = [(k, i) for k, i in self.feed if self.numbers[(k, i)] > after]
        order = ("label", "folder", "media", "skill", "post")
        out = []
        for kind, row_id in sorted(news, key=lambda c: order.index(c[0])):
            if (doc := self.doc(kind, row_id)) is not None:
                out.append(doc)
            else:
                out.append({"kind": kind, "id": row_id, "deleted": True,
                            "age": time.monotonic() - self.gone[(kind, row_id)]})
        return self._answer({"cursor": str(self.total), "more": False, "account": self.about(),
                             "accounts": copy.deepcopy(self.accounts), "changes": out})

    def push(self, change):
        self._asked(("push", copy.deepcopy(change)))
        answer = self._push(change)
        if self.lose_pushes:
            self.lose_pushes -= 1
            raise Unreachable("the answer was lost")
        return self._answer(answer)

    def _push(self, change):
        kind, content = change["kind"], change.get("content")
        row_id = change.get("id") or (change["key"] if kind == "post" else None)
        if change.get("deleted"):
            held = self.doc(kind, row_id) if row_id else None
            if held is not None and change.get("base_rev") and held["rev"] != change["base_rev"]:
                return {"status": "stale", "id": row_id, "doc": held}  # as the cloud's ``push._one``
            if change.get("retire") and held is not None and any(
                    d["status"] in ("pending", "publishing", "published") for d in held["deliveries"]):
                return {"status": "ok"}
            self.drop(kind, row_id)
            return {"status": "ok"}
        if kind != "post" and content is None:
            return {"status": "ok", "id": row_id, "doc": self.doc(kind, row_id)}
        said = (content["parts"][0]["text"] if kind == "post" else content["name"]) if content else None
        if said in self.refuses:
            code, message = self.refuses[said]
            return {"status": "refused", "id": row_id, "error": {"code": code, "message": message}}
        held = self.doc(kind, row_id) if row_id else None
        if content is not None:
            new = kind == "post" and not change.get("id")  # one sent as new is never written over an edit
            base = documents.rev(content) if new else change.get("base_rev")
            if held is not None and base and held["rev"] != base:
                return {"status": "stale", "id": row_id, "doc": held}
            row_id = self.put(kind, content, row_id=row_id, status="draft")
        elif held is None:
            return {"status": "stale", "id": row_id, "doc": None}
        if kind != "post":
            return {"status": "ok", "id": row_id, "doc": self.doc(kind, row_id)}
        refusals, rows = {}, self.docs[(kind, row_id)]["deliveries"]
        for ask in change["deliveries"]["cancel"] if change.get("deliveries") else ():
            rows[:] = [r for r in rows if r["id"] != ask or r["status"] == "published"]
            self.tombstones.add(ask)
        for ask in change["deliveries"]["set"] if change.get("deliveries") else ():
            mine = next((r for r in rows if r["id"] == ask["id"]), None)
            if ask["account"] in self.refuses_deliveries:
                code, message = self.refuses_deliveries[ask["account"]]
                refusals[ask["id"]] = {"code": code, "message": message}
            elif mine is not None:
                mine["at"] = ask["at"]
            elif ask["id"] in self.tombstones:
                refusals[ask["id"]] = {"code": "sync_delivery_gone", "message": "It was taken out of the queue."}
            else:
                rows.append({**delivery(ask["account"], ask["at"], confirmed=ask["confirmed"]), "id": ask["id"]})
                self.tombstones.add(ask["id"])
        live = any(r["status"] in ("pending", "publishing") for r in rows)
        out = any(r["status"] == "published" for r in rows)
        self.docs[(kind, row_id)]["status"] = "scheduled" if live else "archived" if out else "draft"
        self._note(kind, row_id)
        answer = {"status": "ok", "id": row_id, "deliveries": refusals}
        if content and content.get("repeat") and self.refuses_repeats:
            self.docs[(kind, row_id)]["content"]["repeat"] = None
            answer["repeat"] = {"code": "repeat_not_allowed", "message": self.refuses_repeats}
        return {**answer, "doc": self.doc(kind, row_id)}

    def send_file(self, about, body, between=lambda: None):
        self._asked(("send_file", about["name"]))
        if about["name"] in self.refuses:
            raise Refused(429, *self.refuses[about["name"]])
        between()  # as between the parts of a large file
        body.seek(0)
        raw = body.read()
        assert len(raw) == about["size"]
        twin = next((i for i, (held, _) in self.files.items() if held == raw), None)
        if twin:
            return self.doc("media", twin)
        row_id = self.file(raw, about["name"], mime=about["mime"], etag=about["md5"])
        return self.doc("media", row_id)

    def file(self, raw, name, *, mime="image/png", etag=None, **more):
        row_id = str(uuid.uuid4())
        self.files[row_id] = (raw, mime)
        return self.put(
            "media", {"name": name, "alt": None, "folder": None, "keep": True, "source": "upload", **more},
            row_id=row_id, file={"url": f"https://cloud/{row_id}", "mime": mime, "size": len(raw), "etag": etag})

    def fetch_file(self, url, size, between=lambda: None):
        self._asked(("fetch_file", url))
        if url in self.stuck:
            from app.services.cloud_link.client import _file_stuck

            raise _file_stuck("download")
        return io.BytesIO(self.files[url.rsplit("/", 1)[1]][0])


__all__ = ["FakeCloud", "delivery"]
