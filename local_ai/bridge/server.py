"""The bridge's HTTP server (local subscription CLIs): POST /status, /generate, /search, /image, /video,
/video/status, /video/result, /video/ack, /login, /login/status, /login/code, /login/cancel and /logout with the bridge header. Every provider comes from the registry
(``providers.py``); a route serves the providers whose SPEC names its capability.

Logs carry the route, provider, tier, timing, token counts and error codes: never a prompt, an answer, a token
or a credential.
"""
import hmac
import json
import logging
import math
import os
import socket
import select
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .common import (BridgeError, Call, ClientGone, ImageRequest, Request, Settings, VideoRequest,
                     ensure_config_dirs)
from .login import Signins
from .status import Board
from .videos import VideoJobs

HEADER = "X-Postory-Local-AI"
log = logging.getLogger("ai-bridge")
BODY_READ_TIMEOUT = 15
ROUTES = {"/status": "_status", "/generate": "_generate", "/search": "_search", "/image": "_image",
          "/video": "_video", "/video/status": "_video_status", "/video/result": "_video_result",
          "/video/ack": "_video_ack", "/login": "_login", "/login/status": "_login_status",
          "/login/code": "_login_code", "/login/cancel": "_login_cancel", "/logout": "_logout"}
#: How fast /video/result's caller must read: its write deadline is a minute plus a second per this many bytes.
RESULT_BYTES_PER_S = 1024 * 1024


def hold(slot, call, provider):
    """Take one of the provider's slots, polling the call's disconnect and deadline while it waits."""
    while True:
        if call.client_gone():
            raise ClientGone()
        if call.remaining() <= 0:
            raise BridgeError("unavailable", f"The bridge is busy with other {provider} calls; try again.")
        if slot.acquire(timeout=min(.05, call.remaining())):
            try:
                call.check()
            except (ClientGone, BridgeError):
                slot.release()
                raise
            return


class Bridge:
    def __init__(self, settings=None):
        self.settings = settings or Settings()
        s = self.settings
        self.providers = s.providers
        self.board = Board(s, {p: (lambda call, m=m: m.check(s, call)) for p, m in self.providers.items()},
                           reads_limits=[p for p, m in self.providers.items() if m.SPEC.reads_limits])
        self.slots = {p: threading.BoundedSemaphore(s.concurrency) for p in self.providers}
        self.videos = VideoJobs(s, self.board, self.slots, hold)
        self.signins = Signins(s, self.board)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ai-bridge"
    sys_version = ""
    bridge = None  # set by make_server

    def log_message(self, *args):  # the default logs request lines; ours below log no content
        pass

    # ------------------------------------------------------------ plumbing

    def setup(self):
        super().setup()
        self.connection.settimeout(BODY_READ_TIMEOUT)
        self._deadline = time.monotonic() + BODY_READ_TIMEOUT
        self._broken = False

    def _stop_header_read(self):
        try:
            self.connection.shutdown(socket.SHUT_RD)
        except OSError:
            pass

    def handle_one_request(self):
        # A socket timeout alone resets on every byte: also bound a slow header's total read time.
        self._header_timer = threading.Timer(BODY_READ_TIMEOUT, self._stop_header_read)
        self._header_timer.daemon = True
        self._header_timer.start()
        try:
            super().handle_one_request()
        except (ClientGone, OSError):
            self.close_connection = True
        finally:
            self._header_timer.cancel()

    def parse_request(self):
        try:
            return super().parse_request()
        finally:
            self._header_timer.cancel()  # the body has its own absolute read deadline

    def _write(self, data):
        remaining = self._deadline - time.monotonic()
        if self._broken or remaining <= 0:
            self._broken = True
            raise ClientGone()
        try:
            self.connection.settimeout(remaining)
            self.wfile.write(data)
            self.wfile.flush()
        except OSError:
            self._broken = True
            raise ClientGone()

    def end_headers(self):
        # BaseHTTPRequestHandler writes the header buffer directly; give it the same finite budget.
        self.connection.settimeout(max(.001, self._deadline - time.monotonic()))
        super().end_headers()

    def send_response(self, *args, **kwargs):
        self._answered = True
        super().send_response(*args, **kwargs)

    def _refuse(self, status, code, message):
        body = json.dumps({"error": {"code": code, "message": message, "resets_at": None}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self._write(body)
        self.close_connection = True
        log.info("%s %s -> %s %s", self.command, self.path, status, code)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self._write(body)
        self.close_connection = True

    def _gone(self):
        if self._broken:
            return True
        try:
            ready, _, _ = select.select([self.connection], [], [], 0)
            if ready and self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b"":
                self._broken = True
        except BlockingIOError:
            pass
        except OSError:
            self._broken = True
        return self._broken

    def _chunk(self, obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode()
        self._write(b"%x\r\n%s\r\n" % (len(data), data))

    def _not_allowed(self):
        self._refuse(405, "bad_request", "Only POST is accepted.")

    do_GET = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _not_allowed

    def do_POST(self):
        self._broken = False
        self._answered = False
        secret = self.bridge.settings.secret
        if not hmac.compare_digest((self.headers.get(HEADER) or "").encode(), secret.encode()):
            return self._refuse(403, "bad_request", f"The {HEADER} header is required.")
        route = self.path.split("?", 1)[0]
        if route not in ROUTES:
            return self._refuse(404, "bad_request", "Unknown route.")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > self.bridge.settings.max_body:
            return self._refuse(413, "bad_request", "The body is missing or too large.")
        self._deadline = time.monotonic() + BODY_READ_TIMEOUT
        try:
            data = bytearray()
            while len(data) < length:
                remaining = self._deadline - time.monotonic()
                if remaining <= 0:
                    raise socket.timeout()
                self.connection.settimeout(remaining)
                piece = self.rfile.read1(min(65536, length - len(data)))
                if not piece:
                    raise ClientGone()
                data.extend(piece)
            body = json.loads(data or b"{}")
        except socket.timeout:
            self._deadline = time.monotonic() + 1
            return self._refuse(408, "bad_request", "The request body did not arrive in time.")
        except ClientGone:
            self.close_connection = True
            return
        except ValueError:
            return self._refuse(400, "bad_request", "The body must be JSON.")
        if not isinstance(body, dict) and route != "/generate":  # /generate answers in its own NDJSON form
            return self._refuse(400, "bad_request", "The body must be a JSON object.")
        try:
            getattr(self, ROUTES[route])(body)
        except (ClientGone, OSError):
            self.close_connection = True
        except Exception as exc:  # a bridge bug before any answer: still answer, log the type only
            log.info("%s -> 500 %s", route, type(exc).__name__)
            if not self._answered:
                self._refuse(500, "failed", "The bridge failed.")

    # ------------------------------------------------------------ routes

    def _status(self, body):
        started = time.monotonic()
        self._deadline = time.monotonic() + 20
        providers = body.get("providers")
        if providers is not None and (not isinstance(providers, list)
                or any(not isinstance(p, str) or p not in self.bridge.providers for p in providers)):
            self._refuse(400, "bad_request", "providers must name supported subscription providers.")
            return
        out = self.bridge.board.all(providers)
        self._json(out)
        log.info("status %s %.2fs", " ".join(f"{p}={v['state']}" for p, v in out["providers"].items()),
                 time.monotonic() - started)

    def _slot(self, provider, call):
        hold(self.bridge.slots[provider], call, provider)

    def _generate(self, body):
        settings = self.bridge.settings
        try:
            req = Request(body, settings)
        except BridgeError as exc:
            data = (json.dumps({"type": "error", **exc.as_dict()}) + "\n").encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self._write(data)
            self.close_connection = True
            log.info("generate -> 400 bad_request")
            return
        call = Call(req.timeout, self._gone, self._chunk if req.stream else None)
        self._deadline = call.deadline
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        outcome, usage = "done", {}
        held = False
        try:
            self._slot(req.provider, call)
            held = True
            done = self.bridge.providers[req.provider].generate(req, call, settings, self.bridge.board)
            usage = done.get("usage") or {}
            if done["tool_calls"]:
                outcome = "tool_calls=%d" % len(done["tool_calls"])
            self._chunk(done)
        except BridgeError as exc:
            outcome = "error:" + exc.code
            self._deadline = max(self._deadline, time.monotonic() + .1)
            self._chunk({"type": "error", **exc.as_dict()})
        except ClientGone:
            outcome = "client_gone"
        except Exception as exc:  # a bridge bug: the caller gets an error line, the log the type only
            outcome = "error:internal:" + type(exc).__name__
            self._chunk({"type": "error", "code": "failed", "message": "The bridge failed.", "resets_at": None})
        finally:
            if held:
                self.bridge.slots[req.provider].release()
        try:
            self._write(b"0\r\n\r\n")
        except (OSError, ClientGone):
            pass
        log.info("generate provider=%s tier=%s model=%s tools=%d schema=%s images=%d stream=%s -> %s "
                 "in=%s out=%s %.1fs", req.provider, req.tier, req.model, len(req.tools),
                 req.output_schema is not None, sum(p["type"] == "image" for m in req.messages for p in m["parts"]),
                 req.stream, outcome, usage.get("input_tokens"), usage.get("output_tokens"),
                 time.monotonic() - call.started)

    def _search(self, body):
        settings = self.bridge.settings
        provider, query, timeout = body.get("provider"), body.get("query"), body.get("timeout")
        able = settings.able("search")
        if not isinstance(provider, str) or provider not in able or not isinstance(query, str) or not query.strip():
            return self._refuse(400, "bad_request", "provider (one of " + ", ".join(able)
                                + ") and a query string are required.")
        if timeout is None:
            timeout = 180
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
            return self._refuse(400, "bad_request", "timeout must be a positive number of seconds.")
        call = Call(min(max(5, timeout), settings.max_timeout), self._gone)
        self._deadline = call.deadline
        held = False
        outcome = "done"
        try:
            self._slot(provider, call)
            held = True
            out = self.bridge.providers[provider].search(query.strip(), call, settings, self.bridge.board)
            self._json(out)
            outcome = "sources=%d" % len(out["sources"])
        except BridgeError as exc:
            outcome = "error:" + exc.code
            self._deadline = max(self._deadline, time.monotonic() + .1)
            self._json({"error": exc.as_dict()})
        except ClientGone:
            outcome = "client_gone"
        except Exception as exc:
            outcome = "error:internal:" + type(exc).__name__
            self._json({"error": {"code": "failed", "message": "The bridge failed.", "resets_at": None}})
        finally:
            if held:
                self.bridge.slots[provider].release()
        log.info("search provider=%s -> %s %.1fs", provider, outcome, time.monotonic() - call.started)


    def _image(self, body):
        """One picture on a subscription that draws: ``image/png`` bytes, or ``{"error": …}`` as JSON."""
        settings = self.bridge.settings
        try:
            req = ImageRequest(body, settings)
        except BridgeError as exc:
            log.info("image -> 400 bad_request")
            return self._refuse(400, "bad_request", exc.message)
        call = Call(req.timeout, self._gone)
        self._deadline = call.deadline
        held, outcome, size = False, "done", ""
        try:
            self._slot(req.provider, call)
            held = True
            drawn = self.bridge.providers[req.provider].image(req, call, settings, self.bridge.board)
            size = f" {drawn.width}x{drawn.height} {len(drawn.png)}B"
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(drawn.png)))
            self.send_header("X-Image-Model", req.model)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self._write(drawn.png)
            self.close_connection = True
        except BridgeError as exc:
            outcome = "error:" + exc.code
            self._deadline = max(self._deadline, time.monotonic() + .1)
            self._json({"error": exc.as_dict()})
        except ClientGone:
            outcome = "client_gone"
        except Exception as exc:  # a bridge bug: the caller gets an error, the log the type only
            outcome = "error:internal:" + type(exc).__name__
            self._json({"error": {"code": "failed", "message": "The bridge failed.", "resets_at": None}})
        finally:
            if held:
                self.bridge.slots[req.provider].release()
        log.info("image provider=%s model=%s aspect=%s images=%d -> %s%s %.1fs", req.provider, req.model, req.aspect,
                 len(req.images), outcome, size, time.monotonic() - call.started)

    # ------------------------------------------------------------ video jobs

    def _video(self, body):
        """Start one clip on a subscription that makes videos: ``{"job_id": …}``; the job runs in the background."""
        try:
            req = VideoRequest(body, self.bridge.settings)
        except BridgeError as exc:
            log.info("video -> 400 bad_request")
            return self._refuse(400, "bad_request", exc.message)
        try:
            job = self.bridge.videos.start(req, self.bridge.providers[req.provider])
        except BridgeError as exc:
            return self._refuse(503, exc.code, exc.message)
        self._json({"job_id": job.id})
        log.info("video provider=%s model=%s aspect=%s duration=%ss images=%d -> started", req.provider, req.model,
                 req.aspect, req.duration_s, len(req.images))

    def _job(self, body):
        """The job the body names, or None after answering 400 (no id) or 404 (unknown, acknowledged or expired)."""
        job_id = body.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            self._refuse(400, "bad_request", "job_id must be a string.")
            return None
        job = self.bridge.videos.get(job_id)
        if job is None:
            self._refuse(404, "bad_request", "No such video job: unknown, acknowledged or expired.")
        return job

    def _video_status(self, body):
        job = self._job(body)
        if job is not None:
            self._json(job.view())

    def _video_result(self, body):
        """The clip as ``video/mp4``, as often as asked until /video/ack; 409 while running or after a failure."""
        job = self._job(body)
        if job is None:
            return
        if job.state == "running":
            return self._refuse(409, "unavailable", "The video is not made yet.")
        if job.state == "failed":
            return self._json({"error": job.error}, status=409)
        try:
            f = open(job.path, "rb")  # an ack or expiry may remove it meanwhile: an open file still reads whole
        except (OSError, TypeError):
            return self._refuse(404, "bad_request", "No such video job: unknown, acknowledged or expired.")
        with f:
            size = os.fstat(f.fileno()).st_size
            self._deadline = time.monotonic() + 60 + size / RESULT_BYTES_PER_S
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(size))
            self.send_header("X-Video-Model", job.model or "")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            for piece in iter(lambda: f.read(1024 * 1024), b""):
                self._write(piece)
        self.close_connection = True
        log.info("video result provider=%s %dB", job.provider, size)

    def _video_ack(self, body):
        """Forget the job and its clip (a running one is cancelled); a second ack is a 404."""
        job = self._job(body)
        if job is not None:
            self.bridge.videos.ack(job.id)
            self._json({"ok": True})

    # ------------------------------------------------------------ sign-in

    def _provider(self, body):
        """The provider the body names, or None after answering 400."""
        provider = body.get("provider")
        if isinstance(provider, str) and provider in self.bridge.providers:
            return provider
        self._refuse(400, "bad_request", "provider must be one of " + ", ".join(self.bridge.providers) + ".")
        return None

    def _login(self, body):
        provider = self._provider(body)
        if provider:
            self._json(self.bridge.signins.start(provider))
            log.info("login provider=%s -> started", provider)

    def _login_status(self, body):
        provider = self._provider(body)
        if provider:
            self._json(self.bridge.signins.view(provider))

    def _login_code(self, body):
        provider = self._provider(body)
        if not provider:
            return
        try:
            view = self.bridge.signins.paste(provider, body.get("code"))
        except BridgeError as exc:
            return self._refuse(400, "bad_request", exc.message)
        self._json(view)

    def _login_cancel(self, body):
        provider = self._provider(body)
        if provider:
            self._json(self.bridge.signins.cancel(provider))

    def _logout(self, body):
        provider = self._provider(body)
        if provider:
            self._json(self.bridge.signins.logout(provider))


def make_server(settings=None):
    bridge = Bridge(settings)
    handler = type("BoundHandler", (Handler,), {"bridge": bridge})
    server = ThreadingHTTPServer((bridge.settings.host, bridge.settings.port), handler)
    server.daemon_threads = True
    return server, bridge


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(message)s")
    refusal = Settings().refusal()
    if refusal:
        sys.exit(f"bridge: {refusal}")
    ensure_config_dirs()
    server, bridge = make_server()
    log.info("listening on %s:%s (%s, %d calls per provider)", bridge.settings.host, bridge.settings.port,
             " ".join(f"{p}={b}" for p, b in bridge.settings.bins.items()), bridge.settings.concurrency)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
