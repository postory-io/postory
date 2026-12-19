"""Signing a subscription in from the app: the CLI's own login command on a terminal, its link (and one-time code)
read out for the person's browser, the code a provider's page gives back typed into it. Each provider declares its
flow in its SPEC (``providers.Signin``). One sign-in per provider; a new one replaces it. Nothing the CLI prints or
the person pastes is ever logged. Signing out runs the CLI's own logout (agy has none: its login file goes) and is
done only once the status check reads ``logged_out``.

A CLI that drops or ignores the login it already has signs in in a throwaway home, and only a finished sign-in
copies its files into the real one: ``codex login`` revokes the token it finds the moment it starts (12-05: a
probe on a *copy* of the login logged the real one out), and ``agy`` shows no sign-in while it holds a token.
"""
import fcntl
import logging
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
from urllib.parse import urlsplit

from .common import BridgeError, Call, ClientGone, clean_env

log = logging.getLogger("ai-bridge")

LIFETIME_S = 15 * 60        # a one-time code's own lifetime (codex says so)
LOGOUT_S = 15
CODE = re.compile(r"[!-~]{4,2048}")   # what a pasted code may hold: printable, no space or control key
_LINKS = re.compile(r"\x1b\]8;[^;\x07\x1b]*;([^\x07\x1b]+)(?:\x07|\x1b\\)")   # a terminal hyperlink (agy's)
_ESCAPES = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b.")
_ONE_TIME = re.compile(r"(?<![A-Za-z0-9-])([A-Z0-9]{4}-[A-Z0-9]{4,6})(?=[\s&])")
STARTING, WAITING, CHECKING, DONE, FAILED, IDLE = "starting", "waiting", "checking", "done", "failed", "idle"


def plain(text):
    """Terminal output as words: escape sequences out, runs of spaces as one."""
    return re.sub(r"[ \t]+", " ", _ESCAPES.sub(" ", text))


def link_in(text, host):
    """The first whole link to ``host``: a terminal hyperlink, else one printed and ended by a space or line."""
    for url in _LINKS.findall(text) + re.findall(r"https://\S+(?=\s)", plain(text)):
        if urlsplit(url).hostname == host:
            return url
    return None


class Session:
    def __init__(self, provider, spec):
        self.provider, self.flow = provider, spec.signin
        self.state, self.url, self.code, self.reason = STARTING, None, None, None
        self.pasted = False
        self.cancelled = False
        self.master = None
        self.process = None
        self.lock = threading.Lock()

    def view(self):
        return {"state": self.state, "url": self.url, "code": self.code, "reason": self.reason,
                "needs_code": self.flow.pastes_code and self.state == WAITING and not self.pasted}

    def kill(self):
        if self.process is not None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass

    def send(self, data):
        with self.lock:
            if self.master is not None:
                os.write(self.master, data)


class Signins:
    def __init__(self, settings, board, lifetime=LIFETIME_S):
        self.settings, self.board, self.lifetime = settings, board, lifetime
        self.lock = threading.Lock()
        self.sessions = {}

    # ------------------------------------------------------------ the routes' side

    def view(self, provider):
        with self.lock:
            session = self.sessions.get(provider)
        return session.view() if session else {"state": IDLE, "url": None, "code": None, "reason": None,
                                               "needs_code": False}

    def start(self, provider):
        session = Session(provider, self.settings.spec(provider))
        with self.lock:
            old, self.sessions[provider] = self.sessions.get(provider), session
        if old:
            self._stop(old)
        threading.Thread(target=self._run, args=(session,), daemon=True).start()
        return session.view()

    def paste(self, provider, code):
        """Type the code the provider's page gave into the waiting CLI, once: after it the CLI may be on any
        screen, and what is typed there is no longer a code."""
        code = code.strip() if isinstance(code, str) else ""
        if not CODE.fullmatch(code):
            raise BridgeError("bad_request", "code must be the sign-in code, with no spaces.")
        with self.lock:
            session = self.sessions.get(provider)
            if not session or session.state != WAITING or not session.flow.pastes_code or session.pasted:
                raise BridgeError("bad_request", "No sign-in is waiting for a code.")
            session.pasted = True
        try:
            session.send(code.encode())
            time.sleep(.3)  # a terminal UI takes the pasted text before the Enter
            session.send(b"\r")
        except OSError:
            pass  # the CLI ended meanwhile: its run says how
        return session.view()

    def cancel(self, provider):
        with self.lock:
            session = self.sessions.pop(provider, None)
        if session:
            self._stop(session)
        return self.view(provider)

    def logout(self, provider):
        """Sign the subscription out, a sign-in under way stopped first. The answer is a sign-in view: ``idle`` once
        the status check reads logged out, else ``failed``."""
        self.cancel(provider)
        module = self.settings.providers[provider]
        spec, flow = module.SPEC, module.SPEC.signin
        reason = None
        try:
            if flow.logout:
                subprocess.run([self.settings.bins[provider], *flow.logout], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.settings.work_dir,
                               env=clean_env(getattr(module, "CLI_ENV", {}), spec), timeout=LOGOUT_S, check=False)
            else:
                self._drop(os.environ.get(flow.home), flow.keeps)
            self.board.note_allowed(provider)
            self.board.forget(provider)
            if self.board.get(provider, fresh=True, call=Call(20))["state"] != "logged_out":
                reason = "failed"
        except (FileNotFoundError, PermissionError):
            reason = "unavailable"
        except (OSError, subprocess.TimeoutExpired, BridgeError, ClientGone):
            reason = "failed"
        self.board.forget(provider)
        log.info("logout provider=%s -> %s", provider, reason or "done")
        return dict(self.view(provider), state=FAILED if reason else IDLE, reason=reason)

    @staticmethod
    def _drop(home, paths):
        if not home:
            raise OSError("the provider's login home is not set")
        for path in paths:
            try:
                os.remove(os.path.join(home, path))
            except FileNotFoundError:
                pass  # logged out already

    def close(self):
        with self.lock:
            sessions, self.sessions = list(self.sessions.values()), {}
        for session in sessions:
            self._stop(session)

    @staticmethod
    def _stop(session):
        session.cancelled = True
        session.kill()

    # ------------------------------------------------------------ the sign-in's side

    def _run(self, session):
        provider, flow = session.provider, session.flow
        module = self.settings.providers[provider]
        spec = module.SPEC
        outcome = "failed"
        work = tempfile.mkdtemp(prefix="ai-bridge-login-", dir=self.settings.work_dir)
        try:
            env = clean_env(dict(getattr(module, "CLI_ENV", {}), TERM="xterm-256color"), spec)
            home = None
            if flow.keeps:
                home = os.path.join(work, "home")
                os.makedirs(home, mode=0o700)
                env.update({flow.home: home, "HOME": home})
            master, slave = os.openpty()
            try:
                # Wide: a long link stays on one line.
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 2000, 0, 0))
                session.process = subprocess.Popen(
                    [self.settings.bins[provider], *flow.args], stdin=slave, stdout=slave, stderr=slave,
                    cwd=work, env=env, start_new_session=True)
            finally:
                os.close(slave)
            with session.lock:
                session.master = master
            if session.cancelled:
                return
            if self._follow(session, home):
                session.state = CHECKING
                if home:
                    self._keep(home, env_home=os.environ.get(flow.home), paths=flow.keeps)
                self.board.note_allowed(provider)  # a limit seen was the last account's
                self.board.forget(provider)
                state = self.board.get(provider, fresh=True, call=Call(25))["state"]
                if state in ("ready", "limited"):
                    session.state, outcome = DONE, "done"
                else:
                    session.state, session.reason = FAILED, "failed"
        except (FileNotFoundError, PermissionError):
            session.state, session.reason = FAILED, "unavailable"
        except (OSError, BridgeError, ClientGone) as exc:
            outcome = "error:" + type(exc).__name__
            session.state, session.reason = FAILED, "failed"
        finally:
            session.kill()
            with session.lock:
                master, session.master = session.master, None
            if master is not None:
                os.close(master)
            if session.process is not None:
                try:
                    session.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            shutil.rmtree(work, ignore_errors=True)
            if session.state not in (DONE, FAILED):
                session.state, session.reason = FAILED, session.reason or "failed"
            log.info("login provider=%s -> %s", provider, "cancelled" if session.cancelled
                     else session.reason or outcome)

    def _follow(self, session, home):
        """Read the CLI until the sign-in finished (True) or failed (False, ``session.reason`` saying why): its link
        and code out, its menus answered."""
        flow = session.flow
        answers = list(flow.answers)
        seen = ""
        ends = time.monotonic() + self.lifetime
        while not session.cancelled:
            if time.monotonic() >= ends:
                session.state, session.reason = FAILED, "expired"
                return False
            ready, _, _ = select.select([session.master], [], [], .2)
            chunk = b""
            if ready:
                try:
                    chunk = os.read(session.master, 65536)
                except OSError:  # the terminal closed with the CLI
                    chunk = b""
            if chunk:
                seen = (seen + chunk.decode("utf-8", "replace"))[-65536:]
                words = plain(seen)
                for answer in list(answers):
                    if answer[0] in words:
                        answers.remove(answer)
                        session.send(answer[1].encode())
                if session.url is None:
                    session.url = link_in(seen, flow.host)
                if flow.shows_code and session.code is None:
                    found = _ONE_TIME.search(words)
                    session.code = found.group(1) if found else None
                if session.state == STARTING and session.url and (session.code or not flow.shows_code):
                    session.state = WAITING
                # The CLI's own fixed line for a refused code, where it then waits instead of ending.
                if session.pasted and flow.refused and flow.refused in words:
                    break
            exited = session.process.poll()
            if not flow.exits and all(_size(os.path.join(home, p)) for p in flow.keeps):
                time.sleep(.5)  # the file is written whole
                return True
            if exited is not None and not chunk:
                if exited == 0 and flow.exits and all(_size(os.path.join(home, p)) for p in flow.keeps):
                    return True
                break
        session.state = FAILED
        session.reason = "code_rejected" if session.pasted else "failed"
        return False

    @staticmethod
    def _keep(home, env_home, paths):
        """Copy a finished sign-in's files from its throwaway home into the real one, each in one step."""
        if not env_home:
            raise OSError("the provider's login home is not set")
        for path in paths:
            target = os.path.join(env_home, path)
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".signin-", dir=os.path.dirname(target))
            with os.fdopen(fd, "wb") as out, open(os.path.join(home, path), "rb") as new:
                out.write(new.read())
            os.replace(tmp, target)  # mkstemp's 0600


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0
