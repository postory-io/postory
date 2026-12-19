"""Video jobs: a clip takes minutes, so /video starts one in the background and the caller polls it.

A job runs its provider's ``video(req, call, settings, board)`` in a thread holding that provider's slot; the clip
it returns is kept in the job's own private folder and served by /video/result as often as asked, until
/video/ack (after the caller has stored it) or ``LOCAL_AI_VIDEO_KEEP`` seconds after the job ended. Jobs live in
this process only: a bridge restart loses them, and the caller then fails its row (404), never regenerating.
"""
import logging
import os
import secrets
import shutil
import tempfile
import threading
import time

from .common import BridgeError, Call, ClientGone

log = logging.getLogger("ai-bridge")

MAX_JOBS = 8                        # held at once, running or waiting for their ack
MAX_VIDEO_BYTES = 512 * 1024 * 1024
SWEEP_EVERY = 60


class Job:
    def __init__(self, provider, folder):
        self.id = secrets.token_urlsafe(24)
        self.provider = provider
        self.folder = folder
        self.state = "running"      # running | done | failed
        self.error = None           # {code, message, resets_at} when failed
        self.path = None            # the clip, when done
        self.size = 0
        self.model = None
        self.ended = None           # monotonic time it ended
        self.cancelled = False

    def view(self):
        out = {"state": self.state}
        if self.error:
            out["error"] = self.error
        return out


def _mp4(path):
    """A regular file (never a link) of 1 byte to MAX_VIDEO_BYTES with an MP4 ``ftyp`` box first."""
    if not isinstance(path, str) or os.path.islink(path) or not os.path.isfile(path):
        return False
    size = os.path.getsize(path)
    if not 8 <= size <= MAX_VIDEO_BYTES:
        return False
    with open(path, "rb") as f:
        return f.read(8)[4:8] == b"ftyp"


class VideoJobs:
    def __init__(self, settings, board, slots, acquire):
        self.settings, self.board, self.slots, self.acquire = settings, board, slots, acquire
        self.lock = threading.Lock()
        self.jobs = {}
        self._sweeper = None
        self._stop = threading.Event()

    # ------------------------------------------------------------ the routes' side

    def start(self, req, module):
        self.sweep()
        with self.lock:
            if len(self.jobs) >= MAX_JOBS:
                raise BridgeError("unavailable", "Too many videos are held; acknowledge or wait for one.")
            job = Job(req.provider, tempfile.mkdtemp(prefix="ai-bridge-video-", dir=self.settings.work_dir))
            os.chmod(job.folder, 0o700)
            job.model = req.model
            self.jobs[job.id] = job
            if self._sweeper is None or not self._sweeper.is_alive():
                self._sweeper = threading.Thread(target=self._sweep_loop, daemon=True)
                self._sweeper.start()
        req.out_dir = job.folder
        threading.Thread(target=self._run, args=(job, req, module), daemon=True).start()
        return job

    def get(self, job_id):
        self.sweep()
        with self.lock:
            return self.jobs.get(job_id) if isinstance(job_id, str) else None

    def ack(self, job_id):
        """Forget a job and its clip; a running one is cancelled (its CLI killed). False when unknown."""
        with self.lock:
            job = self.jobs.pop(job_id, None) if isinstance(job_id, str) else None
        if job is None:
            return False
        job.cancelled = True
        if job.state != "running":
            shutil.rmtree(job.folder, ignore_errors=True)
        return True

    def sweep(self):
        """Drop every job that ended more than ``video_keep`` seconds ago, with its folder."""
        now = time.monotonic()
        with self.lock:
            old = [j for j in self.jobs.values() if j.ended is not None and now - j.ended >= self.settings.video_keep]
            for job in old:
                del self.jobs[job.id]
        for job in old:
            shutil.rmtree(job.folder, ignore_errors=True)

    def close(self):
        """Cancel every job and remove every folder (the server is stopping)."""
        self._stop.set()
        with self.lock:
            jobs, self.jobs = list(self.jobs.values()), {}
        for job in jobs:
            job.cancelled = True
            if job.state != "running":
                shutil.rmtree(job.folder, ignore_errors=True)

    # ------------------------------------------------------------ the job's side

    def _sweep_loop(self):
        while not self._stop.wait(min(SWEEP_EVERY, max(.05, self.settings.video_keep / 2))):
            self.sweep()
            with self.lock:
                if not self.jobs:
                    self._sweeper = None
                    return

    def _keep(self, job, path):
        if not _mp4(path):
            raise BridgeError("failed", "The provider made no video.")
        target = os.path.join(job.folder, "video.mp4")
        if os.path.realpath(path) != os.path.realpath(target):
            shutil.move(path, target)
        job.size = os.path.getsize(target)
        return target

    def _run(self, job, req, module):
        call = Call(req.timeout, client_gone=lambda: job.cancelled)  # no client: an ack or close cancels it
        held, outcome = False, "done"
        try:
            self.acquire(self.slots[job.provider], call, job.provider)
            held = True
            path = module.video(req, call, self.settings, self.board)
            job.path = self._keep(job, path)
            job.state = "done"
            outcome = f"done {job.size}B"
        except BridgeError as exc:
            job.error, job.state, outcome = exc.as_dict(), "failed", "error:" + exc.code
        except ClientGone:
            job.error = {"code": "failed", "message": "The video was cancelled.", "resets_at": None}
            job.state, outcome = "failed", "cancelled"
        except Exception as exc:  # a bridge or provider bug: the caller reads failed, the log the type only
            job.error = {"code": "failed", "message": "The bridge failed.", "resets_at": None}
            job.state, outcome = "failed", "error:internal:" + type(exc).__name__
        finally:
            if held:
                self.slots[job.provider].release()
            job.ended = time.monotonic()
            if job.state != "done" or job.cancelled:
                job.path = None
                shutil.rmtree(job.folder, ignore_errors=True)
        log.info("video provider=%s model=%s aspect=%s duration=%ss images=%d -> %s %.1fs", job.provider, req.model,
                 req.aspect, req.duration_s, len(req.images), outcome, time.monotonic() - call.started)
