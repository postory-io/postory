"""The bridge end to end over HTTP, with fake CLIs: `python3 -m unittest discover -s local_ai/tests`."""
import base64
import http.client
import io
import json
import logging
import os
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge import common  # noqa: E402
from bridge.common import NotStrict, Settings, drop_null_optionals, strict_schema  # noqa: E402
from bridge.server import make_server  # noqa: E402

FAKES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fakes")
SECRET = "PROMPT-SECRET-7f3a"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake-image-bytes").decode()


def read(path):
    with open(path) as f:
        return f.read()


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie still answers kill 0: read its state where /proc exists
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        pass
    import subprocess
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


#: Variables a test sets for the bridge's process: API keys that must never reach a CLI.
API_KEYS = {"ANTHROPIC_API_KEY": "sk-ant-must-not-pass", "OPENAI_API_KEY": "sk-must-not-pass",
            "XAI_API_KEY": "xai-must-not-pass", "GEMINI_API_KEY": "gemini-must-not-pass"}


class BridgeTest(unittest.TestCase):
    """The bridge over HTTP with every registered provider's fake CLI (tests/fakes/fake_<name>.py) and its own
    login homes (each SPEC's auth_env, under the test's folder)."""

    concurrency = "3"

    def extra_providers(self):
        """Provider modules a test registers beside the registry's (a fake video provider, say)."""
        return {}

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="bridge-test-")
        self.saved_env = {k: os.environ.get(k) for k in API_KEYS}
        os.environ.update(API_KEYS)
        env = {"LOCAL_AI_PORT": "0", "LOCAL_AI_STATUS_TTL": "30", "LOCAL_AI_MAX_CONCURRENCY": self.concurrency}
        self.auth = {}  # login-home variable -> its folder
        for name, module in common.registry().items():
            path = os.path.join(self.dir, name)
            shutil.copy(os.path.join(FAKES, f"fake_{name}.py"), path)
            os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
            env[f"LOCAL_AI_{name.upper()}_BIN"] = path
            for var in module.SPEC.auth_env:
                self.saved_env.setdefault(var, os.environ.get(var))
                self.auth[var] = os.environ[var] = os.path.join(self.dir, "auth", name)
                os.makedirs(self.auth[var], exist_ok=True)
        self.state({})
        self.codex_home = os.environ["CODEX_HOME"]
        os.makedirs(os.path.join(self.codex_home, "generated_images", "someone-elses"))
        settings = Settings(env, providers=dict(common.registry(), **self.extra_providers()))
        self.server, self.bridge = make_server(settings)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.log = io.StringIO()
        self.handler = logging.StreamHandler(self.log)
        logging.getLogger("ai-bridge").addHandler(self.handler)
        logging.getLogger("ai-bridge").setLevel(logging.INFO)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.bridge.videos.close()
        logging.getLogger("ai-bridge").removeHandler(self.handler)
        for f in ("cli.pid", "child.pid"):
            p = os.path.join(self.dir, f)
            if os.path.exists(p):
                try:
                    os.kill(int(read(p)), 9)
                except (ProcessLookupError, ValueError):
                    pass
        shutil.rmtree(self.dir, ignore_errors=True)
        for key, value in self.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    # ------------------------------------------------------------ helpers

    def state(self, st):
        with open(os.path.join(self.dir, "state.json"), "w") as f:
            json.dump(st, f)

    def calls(self, name="calls.jsonl"):
        path = os.path.join(self.dir, name)
        if not os.path.exists(path):
            return []
        return [json.loads(x) for x in read(path).splitlines()]

    def probes(self):
        """The fakes' status probes (claude auth status, codex app-server), with their env."""
        return self.calls("probes.jsonl")

    def post(self, path, body, header=True, method="POST"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Content-Type": "application/json"}
        if header:
            headers["X-Postory-Local-AI"] = "1"
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        resp = conn.getresponse()
        data = resp.read().decode()
        conn.close()
        return resp.status, data

    def generate(self, **body):
        body.setdefault("messages", [{"role": "user", "parts": [{"type": "text", "text": "hi"}]}])
        status, data = self.post("/generate", body)
        lines = [json.loads(x) for x in data.splitlines() if x.strip()]
        return status, lines

    def say(self, scenario, extra=""):
        return [{"role": "user", "parts": [{"type": "text", "text": f"{SECRET} SCENARIO:{scenario} {extra}"}]}]

    def logged(self, text, secs=5):
        """The log, once it holds ``text``: a route logs its line after the response is out."""
        end = time.time() + secs
        while text not in self.log.getvalue() and time.time() < end:
            time.sleep(0.02)
        return self.log.getvalue()

    def wait_dead(self, pid, secs=5):
        end = time.time() + secs
        while time.time() < end:
            if not alive(pid):
                return True
            time.sleep(0.1)
        return False

    def pid(self, name):
        end = time.time() + 5
        p = os.path.join(self.dir, name)
        while time.time() < end and not os.path.exists(p):
            time.sleep(0.05)
        return int(read(p))


class Access(BridgeTest):
    def test_refuses_without_header(self):
        status, data = self.post("/status", {}, header=False)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["error"]["code"], "bad_request")
        status, _ = self.post("/generate", {"provider": "claude"}, header=False)
        self.assertEqual(status, 403)
        self.assertEqual(self.calls(), [])

    def test_refuses_other_methods_and_routes(self):
        for method in ("GET", "OPTIONS", "PUT", "DELETE"):
            status, _ = self.post("/status", None, method=method)
            self.assertEqual(status, 405, method)
        self.assertEqual(self.post("/nope", {})[0], 404)

    def test_bad_requests(self):
        status, lines = self.generate(provider="nope")
        self.assertEqual((status, lines[-1]["type"], lines[-1]["code"]), (400, "error", "bad_request"))
        status, lines = self.generate(provider="claude", messages=[{"role": "user", "parts": [
            {"type": "image", "mime_type": "image/png", "data": "@@not base64@@"}]}])
        self.assertEqual(lines[-1]["code"], "bad_request")
        status, lines = self.generate(provider="claude", tools=[{"name": "bad name!"}])
        self.assertEqual(lines[-1]["code"], "bad_request")
        status, lines = self.generate(provider="claude", tools=2)
        self.assertEqual(lines[-1]["code"], "bad_request")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/generate", body="{not json", headers={"X-Postory-Local-AI": "1"})
        self.assertEqual(conn.getresponse().status, 400)
        self.assertEqual(self.calls(), [])

    def test_with_a_secret_the_plain_header_opens_nothing(self):
        self.bridge.settings.secret = Settings({"LOCAL_AI_BRIDGE_SECRET": "s3cret"}).secret
        self.assertEqual(self.post("/status", {})[0], 403)
        self.bridge.settings.secret = Settings({"LOCAL_AI_BRIDGE_SECRET": ""}).secret
        self.assertEqual(self.post("/status", {})[0], 200)


class StartRefusal(unittest.TestCase):
    """The plain secret opens the bridge to whoever reaches it, so it starts that way only where nobody else can."""

    def test_plain_secret_off_loopback_refuses(self):
        self.assertIn("LOCAL_AI_BRIDGE_SECRET", Settings({"LOCAL_AI_HOST": "0.0.0.0"}).refusal())
        self.assertIn("LOCAL_AI_BRIDGE_SECRET", Settings({"LOCAL_AI_HOST": "0.0.0.0", "LOCAL_AI_BRIDGE_SECRET": "1"}).refusal())

    def test_loopback_a_real_secret_or_the_dev_network_start(self):
        self.assertIsNone(Settings({}).refusal())
        self.assertIsNone(Settings({"LOCAL_AI_HOST": "127.0.0.1"}).refusal())
        self.assertIsNone(Settings({"LOCAL_AI_HOST": "0.0.0.0", "LOCAL_AI_BRIDGE_SECRET": "s3cret"}).refusal())
        self.assertIsNone(Settings({"LOCAL_AI_HOST": "0.0.0.0", "LOCAL_AI_PLAIN_SECRET_OK": "1"}).refusal())


class Notes(unittest.TestCase):
    """The environment notes every call gets: shared, plus Codex's own line; never an agent-instruction name."""

    def test_notes(self):
        shared, claude_note, codex_note = (common.environment_note(None), common.environment_note("claude"),
                                           common.environment_note("codex"))
        self.assertTrue(shared.startswith("# Where you run\n"))
        self.assertIn("[assistant called tool ...]", shared)
        self.assertEqual(claude_note, shared)  # no Claude-only file
        self.assertTrue(codex_note.startswith(shared + "\n- Here the tool interface is the `tool_calls` field"))
        self.assertEqual(common.with_environment("", "claude"), "You are a helpful assistant.\n\n" + shared)
        names = {n.lower() for n in os.listdir(common.NOTES)}
        self.assertFalse(names & {"agents.md", "claude.md", "agent.md"})
        self.assertLess(len(codex_note), 2000)


class Shapes(BridgeTest):
    """Every field of a wrong type gets HTTP 400 bad_request, never a dropped connection or a CLI run."""

    TEXT = [{"role": "user", "parts": [{"type": "text", "text": "hi"}]}]

    def raw(self, path, data):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", path, body=data, headers={"X-Postory-Local-AI": "1"})
        resp = conn.getresponse()
        out = resp.status, resp.getheader("Content-Type"), resp.read().decode()
        conn.close()
        return out

    def test_generate_field_types(self):
        good = {"provider": "claude", "messages": self.TEXT}
        bad = [[], 2, "x", None, {"provider": 2}, {"provider": ["claude"]}, {"provider": {"a": 1}},
               dict(good, tier=3), dict(good, tier=["chat"]), dict(good, system=5), dict(good, effort=["low"]),
               dict(good, effort="max"), dict(good, stream="yes"), dict(good, timeout="10"), dict(good, timeout=True),
               dict(good, timeout=-1), dict(good, output_schema=[]), dict(good, output_schema="x"),
               dict(good, tools=2), dict(good, tools={"a": 1}), dict(good, tools="x"), dict(good, tools=[2]),
               dict(good, tools=[{"name": 3}]), dict(good, tools=[{"name": "a", "description": 3}]),
               dict(good, tools=[{"name": "a", "input_schema": []}]),
               dict(good, tools=[{"name": "a", "input_schema": {"type": "string"}}]),
               dict(good, tools=[{"name": "a", "input_schema": {"properties": []}}]),
               dict(good, tools=[{"name": "a"}, {"name": "a"}]),
               dict(good, messages=None), dict(good, messages=[]), dict(good, messages={"role": "user"}),
               dict(good, messages=[2]), dict(good, messages=[{"role": 1, "parts": []}]),
               dict(good, messages=[{"role": "user", "parts": "hi"}]),
               dict(good, messages=[{"role": "user", "parts": [2]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": ["text"]}]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": "text", "text": 1}]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": "image", "mime_type": ["image/png"],
                                                                "data": PNG}]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": "image", "mime_type": "image/png",
                                                                "data": 12}]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": "tool_call", "name": 1}]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": "tool_call", "name": "a", "args": [1]}]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": "tool_call", "name": "a", "id": {}}]}]),
               dict(good, messages=[{"role": "user", "parts": [{"type": "tool_result", "name": None}]}])]
        for body in bad:
            status, ctype, data = self.raw("/generate", json.dumps(body))
            self.assertEqual(status, 400, body)
            self.assertEqual(ctype, "application/x-ndjson", body)
            line = json.loads(data.strip())
            self.assertEqual((line["type"], line["code"]), ("error", "bad_request"), body)
        self.assertEqual(self.calls(), [])
        self.assertNotIn("Traceback", self.log.getvalue())

    def test_search_and_status_field_types(self):
        for body in ([], 2, "x", None, {"provider": 2, "query": "q"}, {"provider": "claude", "query": 3},
                     {"provider": "claude", "query": ["q"]}, {"provider": "claude", "query": " "},
                     {"provider": "claude", "query": "q", "timeout": "9"},
                     {"provider": "claude", "query": "q", "timeout": False}, {"provider": ["codex"], "query": "q"}):
            status, ctype, data = self.raw("/search", json.dumps(body))
            self.assertEqual(status, 400, body)
            self.assertEqual(json.loads(data)["error"]["code"], "bad_request", body)
        for body in ([], 2, "x"):
            self.assertEqual(self.raw("/status", json.dumps(body))[0], 400, body)
        self.assertEqual(self.calls(), [])

    def test_valid_optional_nulls_still_run(self):
        _, lines = self.generate(provider="claude", tier=None, system=None, effort=None, stream=None, timeout=None,
                                 output_schema=None, tools=None, messages=self.say("text"))
        self.assertEqual(lines[-1]["type"], "done")


class FreshVolume(unittest.TestCase):
    def test_every_declared_login_home_is_created(self):
        root = tempfile.mkdtemp(prefix="bridge-vol-")
        try:
            env = {"HOME": os.path.join(root, "home")}
            for module in common.registry().values():
                for var, path in module.SPEC.auth_env.items():
                    env[var] = root + path  # its image path (/auth/<name>) under the fresh volume
            self.assertGreater(len(env), len(common.registry()))  # every provider declares one
            common.ensure_config_dirs(env)
            for path in env.values():
                self.assertTrue(os.path.isdir(path), path)
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o700, path)
            common.ensure_config_dirs(env)  # existing: untouched
            common.ensure_config_dirs({})  # none set (a host run): nothing made, no error
        finally:
            shutil.rmtree(root)

    def test_the_image_does_not_run_as_root(self):
        dockerfile = read(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Dockerfile"))
        users = [line.split()[1] for line in dockerfile.splitlines() if line.startswith("USER ")]
        self.assertEqual(users[-1:], ["node"])  # uid 1000: the compose files' ai-bridge-init chowns /auth to it

    def test_the_image_sets_every_declared_login_home(self):
        dockerfile = read(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Dockerfile"))
        for module in common.registry().values():
            for var, path in module.SPEC.auth_env.items():
                self.assertTrue(path.startswith("/auth/"), (var, path))
                self.assertIn(f"{var}={path}", dockerfile, f"set {var}={path} in local_ai/Dockerfile's ENV")


class Registry(unittest.TestCase):
    def test_the_tables_postory_reads_come_from_the_registry(self):
        specs = [m.SPEC for m in common.registry().values()]
        self.assertEqual(common.PROVIDERS, tuple(s.name for s in specs))
        self.assertEqual(common.PROVIDERS, ("claude", "codex", "grok", "gemini"))
        self.assertEqual(common.DEFAULT_MODELS["claude"], {"writing": "claude-opus-5-6", "chat": "claude-sonnet-5-6",
                                                           "fast": "claude-haiku-5-5"})
        self.assertEqual(common.DEFAULT_MODELS["codex"], {"writing": "gpt-6.2-sol", "chat": "gpt-6.2-sol",
                                                          "fast": "gpt-6-luna"})
        self.assertEqual(common.DEFAULT_MODELS["grok"], {"writing": "grok-4.7", "chat": "grok-4.7",
                                                         "fast": "grok-4.7-build-fast"})
        self.assertEqual(common.DEFAULT_MODELS["gemini"], {"writing": "gemini-helium-medium",
                                                           "chat": "gemini-helium-medium",
                                                           "fast": "gemini-helium-low"})
        self.assertEqual(common.WRITERS, {"claude": {"opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6"}, "codex": {"astra": "gpt-6.3-astra"},
                                          "grok": {}, "gemini": {"neon": "gemini-4-neon-medium",
                                                                 "carbon": "gemini-4-carbon-medium"}})
        s = Settings({"LOCAL_AI_MODEL_CODEX_FAST": "m", "LOCAL_AI_OVERHEAD_CLAUDE": "7", "LOCAL_AI_CODEX_BIN": "/x"})
        self.assertEqual((s.models["codex"]["fast"], s.overhead, s.bins["codex"], s.bins["claude"]),
                         ("m", {"claude": 7, "codex": 4745, "grok": 5750, "gemini": 10500}, "/x", "claude"))
        self.assertEqual((s.able("chat"), s.able("search"), s.able("image"), s.able("video")),
                         (("claude", "codex", "grok", "gemini"), ("claude", "codex"), ("codex", "grok", "gemini"),
                          ("grok",)))
        self.assertEqual(s.bins["gemini"], "agy")

    def test_loaded_alone_by_its_path_as_postory_s_tests_read_it(self):
        import subprocess
        # A fresh interpreter: the file alone, no package (back/tests/unit/agents/test_local_ai_upkeep.py).
        script = ("import importlib.util, json, sys; spec = importlib.util.spec_from_file_location('c', sys.argv[1]);"
                  " m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m);"
                  " print(json.dumps([m.PROVIDERS, m.WRITERS, m.IMAGE_PROMPT_MAX, m.IMAGE_MAX_REFERENCES,"
                  " m.Settings({}).max_body]))")
        out = subprocess.run([sys.executable, "-c", script, common.__file__], capture_output=True, text=True,
                             check=True, cwd=tempfile.gettempdir()).stdout
        self.assertEqual(json.loads(out), [list(common.PROVIDERS), common.WRITERS, common.IMAGE_PROMPT_MAX,
                                           common.IMAGE_MAX_REFERENCES, Settings({}).max_body])

    def test_a_spec_missing_its_capability_s_function_is_refused(self):
        import types
        from bridge import providers
        module = types.ModuleType("bridge.nope")
        module.SPEC = providers.Spec(name="nope", display="Nope", signin=providers.Signin((), host="example.test"), models=dict.fromkeys(common.TIERS, "m"),
                                     capabilities=frozenset({"chat", "image"}), image_aspects=("1:1",))
        module.check = module.generate = lambda *a: None
        with self.assertRaisesRegex(RuntimeError, "image"):
            providers._checked(module, "nope")
        module.image = lambda *a: None
        self.assertIs(providers._checked(module, "nope"), module)
        with self.assertRaisesRegex(RuntimeError, "SPEC"):
            providers._checked(module, "other")


class Status(BridgeTest):
    def test_selected_providers_do_not_probe_disabled_sibling(self):
        probes = []
        self.bridge.board.checks = {
            name: (lambda call, provider=name: (probes.append(provider) or ("ready", None, None)))
            for name in common.PROVIDERS
        }
        status, data = self.post("/status", {"providers": ["codex"]})
        self.assertEqual(status, 200)
        self.assertEqual(set(json.loads(data)["providers"]), {"codex"})
        self.assertEqual(probes, ["codex"])
        status, data = self.post("/status", {"providers": []})
        self.assertEqual(json.loads(data), {"providers": {}})
        self.assertEqual(probes, ["codex"])
        for providers in ("claude", ["unknown"], [None], [1]):
            self.assertEqual(self.post("/status", {"providers": providers})[0], 400)
        self.assertEqual(probes, ["codex"])

    def test_ready_and_cached(self):
        status, data = self.post("/status", {})
        self.assertEqual(status, 200)
        p = json.loads(data)["providers"]
        self.assertEqual(p["claude"]["state"], "ready")
        self.assertEqual(p["codex"]["state"], "ready")
        self.assertEqual(p["codex"]["account"], {"email": "x", "plan": None})
        self.state({"claude_logged_in": False})
        self.assertEqual(json.loads(self.post("/status", {})[1])["providers"]["claude"]["state"], "ready")  # cached

    def test_logged_out_limited_unavailable(self):
        self.state({"claude_logged_in": False, "codex_limited": True})
        p = json.loads(self.post("/status", {})[1])["providers"]
        self.assertEqual(p["claude"]["state"], "logged_out")
        self.assertEqual(p["codex"]["state"], "limited")
        self.assertEqual(p["codex"]["resets_at"], "2100-01-01T00:00:00Z")
        os.remove(os.path.join(self.dir, "codex"))
        self.bridge.board.forget("codex")
        p = json.loads(self.post("/status", {})[1])["providers"]
        self.assertEqual(p["codex"]["state"], "unavailable")
        self.state({"codex_logged_in": False})
        shutil.copy(os.path.join(FAKES, "fake_codex.py"), os.path.join(self.dir, "codex"))
        os.chmod(os.path.join(self.dir, "codex"), 0o755)
        self.bridge.board.forget("codex")
        self.assertEqual(json.loads(self.post("/status", {})[1])["providers"]["codex"]["state"], "logged_out")


class AuthEnv(BridgeTest):
    """Each provider's CLI gets its own login home (its SPEC's auth_env) on every run and status probe, and no other
    provider's, and never an API key."""

    def own_and_others(self, name):
        own = set(common.registry()[name].SPEC.auth_env)
        return own, set(self.auth) - own

    def test_each_run_and_probe_gets_its_own_login_home(self):
        for name in common.PROVIDERS:
            with self.subTest(provider=name):
                _, lines = self.generate(provider=name, messages=self.say("text"))
                self.assertEqual(lines[-1]["type"], "done")  # the fakes read logged out without their home
                own, others = self.own_and_others(name)
                runs = self.calls()
                probes = [p for p in self.probes() if p["cli"] == name]
                self.assertTrue(runs and probes)
                for seen in (runs[-1]["env"], probes[-1]["env"]):
                    self.assertEqual({k: seen.get(k) for k in own}, {k: self.auth[k] for k in own})
                    self.assertFalse(others & set(seen), others & set(seen))
                    self.assertFalse(set(API_KEYS) & set(seen))

    def test_a_missing_login_home_reads_logged_out(self):
        for name in common.PROVIDERS:
            own, _ = self.own_and_others(name)
            saved = {k: os.environ.pop(k) for k in own}
            try:
                self.bridge.board.forget(name)
                status, data = self.post("/status", {"providers": [name]})
                self.assertEqual(json.loads(data)["providers"][name]["state"], "logged_out", name)
            finally:
                os.environ.update(saved)
                self.bridge.board.forget(name)


class Claude(BridgeTest):
    def test_the_named_model_chats_and_writes(self):
        # The app's two Claude rows: the picked model runs the chat and its writing.
        for writer, model in (("opus", "claude-opus-5-6"), ("sonnet", "claude-sonnet-5-6")):
            for tier in ("chat", "writing"):
                status, lines = self.generate(provider="claude", tier=tier, writer=writer, messages=self.say("text"))
                self.assertEqual((status, lines[-1]["model"]), (200, model))
                argv = self.calls()[-1]["argv"]
                self.assertEqual(argv[argv.index("--model") + 1], model)
        status, lines = self.generate(provider="claude", tier="fast", writer="sonnet", messages=self.say("text"))
        self.assertEqual(lines[-1]["model"], "claude-haiku-5-5")
        status, lines = self.generate(provider="claude", tier="writing", writer="astra", messages=self.say("text"))
        self.assertEqual((status, lines[-1]["code"]), (400, "bad_request"))

    def test_text_streams_and_runs_clean(self):
        status, lines = self.generate(provider="claude", tier="writing", system="Be kind.", stream=True,
                                      messages=self.say("text"))
        self.assertEqual(status, 200)
        self.assertEqual([x["text"] for x in lines if x["type"] == "text_delta"], ["He", "llo"])
        done = lines[-1]
        self.assertEqual((done["type"], done["text"], done["model"]), ("done", "Hello", "claude-opus-5-6"))
        self.assertEqual(done["usage"], {"input_tokens": 603, "output_tokens": 7, "cached_input_tokens": 500,
                                         "overhead_tokens": 585})
        call = self.calls()[-1]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        for flag in ("--strict-mcp-config", "--no-session-persistence", "--restricted", "--disable-slash-commands"):
            self.assertIn(flag, argv)
        self.assertNotIn("--mcp-config", argv)
        self.assertNotIn("--allowedTools", argv)
        self.assertEqual(call["system"], "Be kind.\n\n" + common.environment_note("claude"))
        self.assertEqual(call["cwd_files"], [])
        self.assertNotIn("ANTHROPIC_API_KEY", call["env"])
        self.assertNotIn("OPENAI_API_KEY", call["env"])
        self.assertEqual(call["env"].get("CLAUDE_CODE_DISABLE_CLAUDE_MDS"), "1")
        self.assertNotEqual(call["pgid"], os.getpgid(0))
        self.assertNotIn(SECRET, self.log.getvalue())
        self.assertIn("provider=claude", self.log.getvalue())

    def test_no_deltas_without_stream(self):
        _, lines = self.generate(provider="claude", messages=self.say("text"))
        self.assertEqual([x["type"] for x in lines], ["done"])

    def test_tool_calls_stop_the_cli(self):
        t = time.time()
        _, lines = self.generate(provider="claude", tools=[
            {"name": "create_post", "description": "d", "input_schema": {"type": "object", "properties": {}}},
            {"name": "list_scheduled", "description": "d"}], messages=self.say("tool"))
        self.assertLess(time.time() - t, 10)
        done = lines[-1]
        self.assertEqual(done["tool_calls"], [{"id": "toolu_1", "name": "create_post", "args": {"topic": "spring sale"}},
                                              {"id": "toolu_2", "name": "list_scheduled", "args": {"days": 7}}])
        self.assertEqual(done["text"], "On it.")
        self.assertTrue(self.wait_dead(self.pid("cli.pid")))
        self.assertTrue(self.wait_dead(self.pid("child.pid")))
        call = self.calls()[-1]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "mcp__adk__create_post,mcp__adk__list_scheduled")
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual([t["name"] for t in call["tools"]], ["create_post", "list_scheduled"])
        self.assertEqual(call["tools"][1]["inputSchema"], {"type": "object", "properties": {}})
        self.assertTrue(call["mcp"]["mcpServers"]["adk"]["args"][0].endswith("mcp_stub.py"))

    def test_structured(self):
        _, lines = self.generate(provider="claude", output_schema={"type": "object", "properties": {
            "title": {"type": "string"}}}, messages=self.say("text"))
        self.assertEqual(lines[-1]["structured"], {"title": "T"})
        self.assertEqual(json.loads(lines[-1]["text"]), {"title": "T"})

    def test_history_and_photo_in_order(self):
        messages = [
            {"role": "user", "parts": [{"type": "text", "text": "SCENARIO:echo look"},
                                       {"type": "image", "mime_type": "image/png", "data": PNG}]},
            {"role": "model", "parts": [{"type": "text", "text": "Checking."},
                                        {"type": "tool_call", "id": "c1", "name": "list_scheduled", "args": {"days": 7}}]},
            {"role": "user", "parts": [{"type": "tool_result", "id": "c1", "name": "list_scheduled",
                                        "result": {"posts": ["Thu 10:00"]}}]},
        ]
        _, lines = self.generate(provider="claude", system="S", messages=messages)
        content = json.loads(lines[-1]["text"])
        self.assertEqual([b["type"] for b in content], ["text", "image", "text"])
        self.assertTrue(content[0]["text"].startswith("[user]\nSCENARIO:echo look"))
        self.assertEqual(content[1]["source"], {"type": "base64", "media_type": "image/png", "data": PNG})
        self.assertIn('[assistant]\nChecking.\n[assistant called tool list_scheduled (call c1)] {"days":7}',
                      content[2]["text"])
        self.assertIn('[user]\n[tool list_scheduled returned (call c1)] {"posts":["Thu 10:00"]}', content[2]["text"])
        self.assertTrue(self.calls()[-1]["system"].startswith("S\n\n# Where you run\n"))

    def test_limit_and_status(self):
        _, lines = self.generate(provider="claude", messages=self.say("limit"))
        self.assertEqual(lines[-1], {"type": "error", "code": "limited", "resets_at": "2100-01-01T00:00:00Z",
                                     "message": "The Claude subscription's usage limit is reached."})
        p = json.loads(self.post("/status", {})[1])["providers"]["claude"]
        self.assertEqual((p["state"], p["resets_at"]), ("limited", "2100-01-01T00:00:00Z"))

    def test_logged_out(self):
        _, lines = self.generate(provider="claude", messages=self.say("logged_out"))
        self.assertEqual((lines[-1]["type"], lines[-1]["code"]), ("error", "logged_out"))

    def test_timeout_kills_the_group(self):
        t = time.time()
        _, lines = self.generate(provider="claude", timeout=2, messages=self.say("hang"))
        self.assertLess(time.time() - t, 6)
        self.assertEqual((lines[-1]["type"], lines[-1]["code"]), ("error", "failed"))
        self.assertTrue(self.wait_dead(self.pid("cli.pid")))
        self.assertTrue(self.wait_dead(self.pid("child.pid")))

    def test_disconnect_kills_the_cli(self):
        body = json.dumps({"provider": "claude", "stream": True, "messages": self.say("slow")}).encode()
        sock = socket.create_connection(("127.0.0.1", self.port))
        sock.sendall(b"POST /generate HTTP/1.1\r\nHost: x\r\nX-Postory-Local-AI: 1\r\nContent-Type: application/json"
                     b"\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        sock.recv(4096)
        pid = self.pid("cli.pid")
        sock.close()
        self.assertTrue(self.wait_dead(pid, 8))
        time.sleep(0.3)
        self.assertIn("client_gone", self.log.getvalue())

    def test_search(self):
        status, data = self.post("/search", {"provider": "claude", "query": f"{SECRET} SCENARIO:search"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"content": "Facts [1].", "sources": [{"url": "https://example.com/a",
                                                                                  "title": "A"}]})
        call = self.calls()[-1]
        argv = call["argv"]
        self.assertTrue(call["system"].endswith(common.environment_note("claude")))
        self.assertEqual(argv[argv.index("--tools") + 1], "WebSearch")
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "WebSearch")
        self.assertNotIn(SECRET, self.log.getvalue())

    def test_an_answer_with_no_search_behind_it_is_dropped(self):
        for provider in ("claude", "codex"):
            status, data = self.post("/search", {"provider": provider, "query": "SCENARIO:unsearched"})
            self.assertEqual((status, json.loads(data)), (200, {"content": "", "sources": []}), provider)


class Codex(BridgeTest):
    def test_text_runs_locked_down(self):
        _, lines = self.generate(provider="codex", tier="fast", system="Be kind.", messages=self.say("text"))
        done = lines[-1]
        self.assertEqual((done["text"], done["model"]), ("Hello", "gpt-6-luna"))
        self.assertEqual(done["usage"], {"input_tokens": 5000, "output_tokens": 9, "cached_input_tokens": 2400,
                                         "overhead_tokens": 4745})
        call = self.calls()[-1]
        argv, cfg = call["argv"], call["config"]
        for feature in ("shell_tool", "unified_exec", "apps", "plugins", "browser_use", "computer_use",
                        "image_generation", "multi_agent", "memories", "hooks", "view_image", "code_mode_host"):
            self.assertEqual(argv[argv.index(feature) - 1], "--disable", feature)
        for flag in ("--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "--json"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")
        self.assertEqual(cfg["web_search"], '"disabled"')
        self.assertEqual(cfg["approval_policy"], '"never"')
        self.assertEqual(cfg["model_reasoning_effort"], '"low"')
        self.assertNotIn("mcp_servers.adk.command", cfg)
        self.assertEqual(call["system"], "Be kind.\n\n" + common.environment_note("codex"))
        self.assertEqual(call["cwd_files"], [])
        self.assertEqual(os.path.realpath(call["cwd"]), os.path.realpath(call["C"]))
        self.assertNotIn("OPENAI_API_KEY", call["env"])
        self.assertNotIn("ANTHROPIC_API_KEY", call["env"])
        self.assertNotIn(SECRET, self.log.getvalue())

    def test_a_named_model_chats_and_writes_and_the_fast_tier_stays(self):
        # The app's ChatGPT 6.3 Astra row: Astra runs the chat and its writing; the fast tier is Luna's.
        argv = lambda: self.calls()[-1]["argv"]  # noqa: E731
        self.generate(provider="codex", tier="writing", messages=self.say("text"))
        self.assertEqual(argv()[argv().index("-m") + 1], "gpt-6.2-sol")
        self.generate(provider="codex", tier="writing", writer="astra", messages=self.say("text"))
        self.assertEqual(argv()[argv().index("-m") + 1], "gpt-6.3-astra")
        self.generate(provider="codex", tier="chat", writer="astra", messages=self.say("text"))
        self.assertEqual(argv()[argv().index("-m") + 1], "gpt-6.3-astra")
        self.generate(provider="codex", tier="fast", writer="astra", messages=self.say("text"))
        self.assertEqual(argv()[argv().index("-m") + 1], "gpt-6-luna")
        for writer in ("sonnet", "sol", 3):
            status, lines = self.generate(provider="codex", tier="writing", writer=writer, messages=self.say("text"))
            self.assertEqual((status, lines[-1]["code"]), (400, "bad_request"), writer)

    def test_effort_and_writing_default(self):
        self.generate(provider="codex", tier="writing", messages=self.say("text"))
        self.assertEqual(self.calls()[-1]["config"]["model_reasoning_effort"], '"medium"')
        self.generate(provider="codex", tier="fast", effort="high", messages=self.say("text"))
        self.assertEqual(self.calls()[-1]["config"]["model_reasoning_effort"], '"high"')

    def test_structured_strict_schema(self):
        schema = {"type": "object", "properties": {"title": {"type": "string"}, "note": {"type": "string"},
                                                   "tags": {"type": "array", "items": {"type": "string"}}},
                  "required": ["title"]}
        _, lines = self.generate(provider="codex", output_schema=schema, messages=self.say("text"))
        self.assertEqual(lines[-1]["structured"], {"title": "T", "tags": ["a"]})
        sent = self.calls()[-1]["schema"]
        self.assertEqual(sent["required"], ["title", "note", "tags"])
        self.assertFalse(sent["additionalProperties"])
        self.assertEqual(sent["properties"]["note"]["type"], ["string", "null"])

    TOOLS = [{"name": "create_post", "description": "Make a post.", "input_schema": {
        "type": "object", "properties": {"actions": {"type": "array", "items": {"anyOf": [
            {"type": "object", "properties": {"kind": {"enum": ["create"]}}, "required": ["kind"]}]}}}}}]

    def test_tool_calls_through_the_envelope(self):
        _, lines = self.generate(provider="codex", tools=self.TOOLS, messages=self.say("tool"))
        calls = lines[-1]["tool_calls"]
        self.assertEqual([(c["name"], c["args"]) for c in calls], [("create_post", {"topic": "spring sale"})])
        self.assertTrue(calls[0]["id"].startswith("call_"))
        self.assertEqual(lines[-1]["text"], "")
        call = self.calls()[-1]
        self.assertIsNone(call["tools"])  # no MCP server, and code mode off
        self.assertEqual(call["argv"][call["argv"].index("code_mode_host") - 1], "--disable")
        self.assertEqual(call["schema"]["properties"]["tool_calls"]["items"]["properties"]["tool"]["enum"],
                         ["create_post"])
        self.assertFalse(call["schema"]["additionalProperties"])
        # the whole schema, nested union and its field names included, reaches the model as text
        self.assertIn("## create_post\nMake a post.\nArguments schema: "
                      + json.dumps(self.TOOLS[0]["input_schema"], separators=(",", ":")), call["system"])
        self.assertLess(call["system"].index(common.environment_note("codex")), call["system"].index("# Tools"))

    def test_tools_offered_but_answered(self):
        _, lines = self.generate(provider="codex", tools=self.TOOLS, stream=True, messages=self.say("text"))
        self.assertEqual((lines[-1]["text"], lines[-1]["tool_calls"]), ("Hello", []))
        self.assertEqual(lines[0], {"type": "text_delta", "text": "Hello"})

    def test_unreadable_tool_call_fails(self):
        _, lines = self.generate(provider="codex", tools=self.TOOLS, messages=self.say("badtool"))
        self.assertEqual((lines[-1]["type"], lines[-1]["code"]), ("error", "failed"))

    def test_command_is_stopped(self):
        _, lines = self.generate(provider="codex", messages=self.say("command"))
        self.assertEqual((lines[-1]["type"], lines[-1]["code"]), ("error", "failed"))
        self.assertTrue(self.wait_dead(self.pid("cli.pid")))

    def test_failure_reads_the_limit(self):
        self.state({"codex_limited": True})
        _, lines = self.generate(provider="codex", messages=self.say("fail"))
        self.assertEqual((lines[-1]["code"], lines[-1]["resets_at"]), ("limited", "2100-01-01T00:00:00Z"))
        self.state({"codex_logged_in": False})
        self.bridge.board.forget("codex")  # changing credentials expires the verified cached limit
        _, lines = self.generate(provider="codex", messages=self.say("fail"))
        self.assertEqual(lines[-1]["code"], "logged_out")
        n = len(self.calls())
        _, lines = self.generate(provider="codex", messages=self.say("text"))  # known logged out: no CLI run
        self.assertEqual(lines[-1]["code"], "logged_out")
        self.assertEqual(len(self.calls()), n)
        self.state({})
        self.bridge.board.forget("codex")
        _, lines = self.generate(provider="codex", messages=self.say("fail"))
        self.assertEqual(lines[-1]["code"], "failed")
        _, lines = self.generate(provider="codex", messages=self.say("text"))  # a fresh ready status runs it
        self.assertEqual(lines[-1]["type"], "done")

    def test_photo_and_history(self):
        messages = [{"role": "user", "parts": [{"type": "text", "text": "what is this"},
                                               {"type": "image", "mime_type": "image/png", "data": PNG}]},
                    {"role": "model", "parts": [{"type": "text", "text": "A picture."}]},
                    {"role": "user", "parts": [{"type": "text", "text": "SCENARIO:text and now?"}]}]
        self.generate(provider="codex", messages=messages)
        call = self.calls()[-1]
        self.assertEqual(call["images"], [base64.b64decode(PNG).hex()])
        self.assertIn("[user]\nwhat is this\n[image 1, attached]\n", call["prompt"])
        self.assertIn("[assistant]\nA picture.", call["prompt"])
        self.assertIn("[assistant called tool ...]", call["system"])
        self.assertEqual(call["cwd_files"], [])

    def test_search(self):
        status, data = self.post("/search", {"provider": "codex", "query": "SCENARIO:search"})
        self.assertEqual(json.loads(data), {"content": "Fact [1].", "sources": [{"url": "https://example.org/b",
                                                                                 "title": "B"}]})
        self.assertEqual(self.calls()[-1]["config"]["web_search"], '"live"')
        self.assertNotIn("code_mode_host", self.calls()[-1]["argv"])  # web search is reached through code mode
        self.assertTrue(self.calls()[-1]["system"].endswith(common.environment_note("codex")))


class Image(BridgeTest):
    def draw(self, **body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", "/image", body=json.dumps(body),
                     headers={"Content-Type": "application/json", "X-Postory-Local-AI": "1"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, resp.getheader("Content-Type"), data

    def generated(self):
        return sorted(os.listdir(os.path.join(self.codex_home, "generated_images")))

    def test_draws_a_png_with_only_the_image_tool_on(self):
        status, kind, data = self.draw(prompt=f"{SECRET} SCENARIO:draw a lake", aspect="4:5")
        self.assertEqual((status, kind), (200, "image/png"))
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual((int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")), (1122, 1402))
        call = self.calls()[-1]
        argv = call["argv"]
        disabled = [argv[i + 1] for i, x in enumerate(argv) if x == "--disable"]
        self.assertNotIn("image_generation", disabled)
        for feature in ("shell_tool", "unified_exec", "apps", "plugins", "browser_use", "computer_use",
                        "multi_agent", "memories", "hooks", "view_image"):
            self.assertIn(feature, disabled)
        self.assertNotIn("code_mode_host", disabled)  # the image tool is reached through code mode
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-6-luna")
        self.assertEqual(call["config"]["web_search"], '"disabled"')
        self.assertIn("exactly once", call["system"])
        self.assertTrue(call["prompt"].endswith("Output aspect ratio: 4:5 (portrait: taller than wide)."))
        self.assertNotIn("OPENAI_API_KEY", call["env"])
        self.assertEqual(call["cwd_files"], [])
        # the call's own thread folder is gone; another's stays
        self.assertEqual(self.generated(), ["someone-elses"])
        self.assertNotIn(SECRET, self.log.getvalue())
        self.assertIn("image provider=codex", self.logged("image provider=codex"))
        # every other call keeps the image tool off
        self.generate(provider="codex", messages=self.say("text"))
        argv = self.calls()[-1]["argv"]
        self.assertEqual(argv[argv.index("image_generation") - 1], "--disable")

    def test_reference_photos_are_attached(self):
        img = {"mime_type": "image/png", "data": PNG}
        status, _, _ = self.draw(prompt="SCENARIO:draw repaint it", aspect="16:9", images=[img, img])
        self.assertEqual(status, 200)
        call = self.calls()[-1]
        self.assertEqual(call["images"], [base64.b64decode(PNG).hex()] * 2)
        self.assertIn("The 2 attached photos, in order, are the reference.", call["prompt"])

    def test_no_picture_is_a_plain_failure(self):
        status, kind, data = self.draw(prompt="SCENARIO:noimage", aspect="1:1")
        self.assertEqual((status, kind), (200, "application/json"))
        self.assertEqual(json.loads(data)["error"]["code"], "failed")
        self.assertEqual(self.generated(), ["someone-elses"])

    def test_a_thread_id_of_another_shape_is_never_a_path(self):
        status, _, data = self.draw(prompt="SCENARIO:badthread")
        self.assertEqual(json.loads(data)["error"]["code"], "failed")
        self.assertTrue(os.path.isdir(os.path.join(self.codex_home, "generated_images", "someone-elses")))

    def test_logged_out_limited_and_timeout(self):
        self.state({"codex_logged_in": False})
        _, _, data = self.draw(prompt="SCENARIO:fail")
        self.assertEqual(json.loads(data)["error"]["code"], "logged_out")
        self.state({"codex_limited": True})
        self.bridge.board.forget("codex")
        _, _, data = self.draw(prompt="SCENARIO:fail")
        self.assertEqual(json.loads(data)["error"]["code"], "limited")
        self.state({})
        self.bridge.board.forget("codex")
        _, _, data = self.draw(prompt="SCENARIO:drawhang", timeout=2)
        self.assertEqual(json.loads(data)["error"]["code"], "failed")
        self.assertTrue(self.wait_dead(self.pid("cli.pid")))
        self.assertEqual(self.generated(), ["someone-elses"])  # killed mid-draw: its folder removed too

    def test_bad_requests(self):
        for body in ({"prompt": ""}, {"prompt": "x", "aspect": "3:2"}, {"prompt": "x", "provider": "claude"},
                     {"prompt": "x", "images": [{"mime_type": "image/png", "data": PNG}] * 4},
                     {"prompt": "x", "images": [{"mime_type": "text/plain", "data": PNG}]}, {"prompt": 5}):
            status, _, data = self.draw(**body)
            self.assertEqual((status, json.loads(data)["error"]["code"]), (400, "bad_request"), body)
        self.assertEqual(self.calls(), [])

    def test_the_longest_prompt_postory_sends_is_drawn_whole(self):
        # Postory's longest picture prompt (9,494 on 12-03) is within the limit; one past it is refused.
        head = "SCENARIO:draw "
        status, kind, _ = self.draw(prompt=head + "x" * (common.IMAGE_PROMPT_MAX - len(head)))
        self.assertEqual((status, kind), (200, "image/png"))
        self.assertEqual(len(self.calls()), 1)
        status, _, data = self.draw(prompt=head + "x" * (common.IMAGE_PROMPT_MAX - len(head) + 1))
        self.assertEqual((status, json.loads(data)["error"]["code"]), (400, "bad_request"))

    def test_its_limits_are_the_numbers_postory_holds_to(self):
        import ast

        client = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                              "back", "local_ai", "bridge.py")
        if not os.path.exists(client):
            self.skipTest("the bridge alone, without Postory's back/")
        def value(node):  # a number, or a product of numbers (64 * 1024 * 1024)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
                return value(node.left) * value(node.right)
            return ast.literal_eval(node)

        consts = {node.targets[0].id: value(node.value) for node in ast.parse(read(client)).body
                  if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                  and node.targets[0].id in ("IMAGE_PROMPT_MAX", "MAX_BODY_BYTES")}
        self.assertEqual(consts["IMAGE_PROMPT_MAX"], common.IMAGE_PROMPT_MAX)
        self.assertEqual(consts["MAX_BODY_BYTES"], Settings({}).max_body)


def fake_provider(name, **spec):
    """A provider module registered in a test: its SPEC (with the given capabilities and shapes) and a check that
    reads ready; the test adds the functions its capabilities name."""
    import types
    from bridge import providers
    module = types.ModuleType(f"bridge.{name}")
    module.SPEC = providers.Spec(name=name, display=name.title(),
                                 signin=providers.Signin((), host="example.test"), models=dict.fromkeys(common.TIERS, f"{name}-model"), **spec)
    module.check = lambda settings, call=None: ("ready", None, None)
    return module


PAINTED = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x02\xd0\x00\x00\x05\x00painted"


class ImageByProvider(BridgeTest):
    """/image serves every provider whose SPEC draws, each with its own aspects; any other is refused."""

    def extra_providers(self):
        painter = fake_provider("painter", capabilities=frozenset({"image"}), image_aspects=("9:16",))
        painter.seen = []

        def image(req, call, settings, board):
            painter.seen.append((req.provider, req.aspect, req.model, len(req.images)))
            return common.Drawn(PAINTED, 720, 1280, 0.1)
        painter.image = image
        self.painter = painter
        return {"painter": painter}

    def draw(self, **body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", "/image", body=json.dumps(body), headers={"X-Postory-Local-AI": "1"})
        resp = conn.getresponse()
        out = resp.status, resp.getheader("Content-Type"), resp.getheader("X-Image-Model"), resp.read()
        conn.close()
        return out

    def test_a_provider_without_the_image_capability_is_refused(self):
        for name in [p for p in self.bridge.providers if p not in self.bridge.settings.able("image")]:
            status, data = self.post("/image", {"provider": name, "prompt": "SCENARIO:draw"})
            self.assertEqual((status, json.loads(data)["error"]["code"]), (400, "bad_request"), name)
            self.assertIn("codex, grok, gemini, painter", json.loads(data)["error"]["message"])
        self.assertEqual((self.calls(), self.painter.seen), ([], []))

    def test_dispatch_and_aspects_go_by_provider(self):
        self.assertEqual(self.draw(provider="painter", prompt="a lake", aspect="9:16"),
                         (200, "image/png", "painter-model", PAINTED))
        self.assertEqual(self.painter.seen, [("painter", "9:16", "painter-model", 0)])
        self.assertEqual(self.calls(), [])  # codex never ran
        self.assertIn("image provider=painter", self.logged("image provider=painter"))
        status, _, _, data = self.draw(provider="painter", prompt="a lake", aspect="4:5")
        self.assertEqual((status, json.loads(data)["error"]["code"]), (400, "bad_request"))  # codex's shape
        self.assertEqual(self.draw(provider="codex", prompt="SCENARIO:draw", aspect="9:16")[0], 400)  # painter's
        status, kind, model, _ = self.draw(prompt="SCENARIO:draw")  # no provider: the first that draws, codex
        self.assertEqual((status, kind, model, self.calls()[-1]["argv"][0]), (200, "image/png", "gpt-6-luna", "exec"))
        self.assertTrue(self.bridge.slots["painter"].acquire(blocking=False))
        self.bridge.slots["painter"].release()


MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00clip" * 1000


class VideoJob(BridgeTest):
    """The /video job contract on a fake provider registered in the test (no real provider makes videos yet)."""

    concurrency = "1"

    def extra_providers(self):
        reel = fake_provider("reel", capabilities=frozenset({"video"}), video_aspects=("16:9", "9:16"),
                             video_max_s=10)
        reel.seen = []
        reel.release = threading.Event()

        def video(req, call, settings, board):
            reel.seen.append({"aspect": req.aspect, "duration_s": req.duration_s, "images": len(req.images),
                              "model": req.model, "out_dir": req.out_dir, "timeout": req.timeout})
            scenario = req.prompt.split("SCENARIO:", 1)[1].split()[0] if "SCENARIO:" in req.prompt else "ok"
            if scenario == "wait":  # until the test lets it go, or the job is cancelled or out of time
                while not reel.release.wait(.02):
                    call.check()
            if scenario == "limited":
                raise common.BridgeError("limited", "The Reel subscription's usage limit is reached.",
                                         "2100-01-01T00:00:00Z")
            if scenario == "notmp4":
                path = os.path.join(req.out_dir, "x.mp4")
                with open(path, "wb") as f:
                    f.write(b"not a video at all")
                return path
            if scenario == "bug":
                raise ValueError("a provider bug")
            elsewhere = os.path.join(self.dir, "made.mp4")  # a file outside the job's folder is moved into it
            with open(elsewhere if scenario == "elsewhere" else os.path.join(req.out_dir, "clip.mp4"), "wb") as f:
                f.write(MP4)
            return f.name
        reel.video = video
        self.reel = reel
        return {"reel": reel}

    def setUp(self):
        super().setUp()
        self.bridge.settings.work_dir = self.dir

    def start(self, scenario="ok", **body):
        body = dict({"provider": "reel", "prompt": f"{SECRET} SCENARIO:{scenario}", "aspect": "9:16",
                     "duration_s": 6, "images": [{"mime_type": "image/png", "data": PNG}]}, **body)
        status, data = self.post("/video", body)
        self.assertEqual(status, 200, data)
        return json.loads(data)["job_id"]

    def status(self, job_id):
        status, data = self.post("/video/status", {"job_id": job_id})
        return status, json.loads(data)

    def wait(self, job_id, secs=5):
        end = time.time() + secs
        while time.time() < end:
            status, data = self.status(job_id)
            if data.get("state") != "running":
                return data
            time.sleep(.02)
        self.fail("the job never ended")

    def result(self, job_id):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", "/video/result", body=json.dumps({"job_id": job_id}),
                     headers={"X-Postory-Local-AI": "1"})
        resp = conn.getresponse()
        out = resp.status, resp.getheader("Content-Type"), resp.read()
        conn.close()
        return out

    def folders(self):
        return [n for n in os.listdir(self.dir) if n.startswith("ai-bridge-video-")]

    def test_start_status_result_twice_ack_then_404(self):
        job = self.start("wait")
        self.assertEqual(self.status(job), (200, {"state": "running"}))
        self.assertEqual(self.result(job)[0], 409)  # not made yet
        self.reel.release.set()
        self.assertEqual(self.wait(job), {"state": "done"})
        for _ in range(2):  # repeatable until the ack
            self.assertEqual(self.result(job), (200, "video/mp4", MP4))
        self.assertEqual(self.reel.seen[0]["aspect"], "9:16")
        self.assertEqual((self.reel.seen[0]["duration_s"], self.reel.seen[0]["images"]), (6, 1))
        self.assertEqual(self.reel.seen[0]["model"], "reel-model")
        self.assertEqual(os.path.dirname(self.reel.seen[0]["out_dir"]), self.dir)
        self.assertEqual(len(self.folders()), 1)
        self.assertEqual(self.post("/video/ack", {"job_id": job}), (200, '{"ok": true}'))
        self.assertEqual(self.folders(), [])
        for route in ("/video/status", "/video/result", "/video/ack"):
            status, data = self.post(route, {"job_id": job})
            self.assertEqual((status, json.loads(data)["error"]["code"]), (404, "bad_request"), route)
        self.assertTrue(self.bridge.slots["reel"].acquire(blocking=False))  # the job let its slot go
        self.bridge.slots["reel"].release()
        self.assertNotIn(SECRET, self.log.getvalue())
        self.assertNotIn(job, self.log.getvalue())
        self.assertIn("video provider=reel", self.log.getvalue())

    def test_a_clip_made_elsewhere_is_kept_in_the_job_s_folder(self):
        job = self.start("elsewhere")
        self.assertEqual(self.wait(job), {"state": "done"})
        self.assertFalse(os.path.exists(os.path.join(self.dir, "made.mp4")))
        self.assertEqual(self.result(job)[2], MP4)

    def test_expiry_removes_an_unacknowledged_job(self):
        self.bridge.settings.video_keep = .2
        job = self.start()
        self.assertEqual(self.wait(job), {"state": "done"})
        time.sleep(.6)  # the sweeper's own pass, no request needed
        self.assertEqual(self.folders(), [])
        self.assertEqual(self.status(job)[0], 404)

    def test_failures_are_states_and_keep_no_file(self):
        job = self.start("limited")
        self.assertEqual(self.wait(job), {"state": "failed", "error": {
            "code": "limited", "message": "The Reel subscription's usage limit is reached.",
            "resets_at": "2100-01-01T00:00:00Z"}})
        status, _, data = self.result(job)
        self.assertEqual((status, json.loads(data)["error"]["code"]), (409, "limited"))
        for scenario in ("notmp4", "bug"):
            job = self.start(scenario)
            self.assertEqual(self.wait(job)["error"]["code"], "failed", scenario)
        self.assertEqual(self.folders(), [])
        self.assertIn("error:internal:ValueError", self.log.getvalue())

    def test_an_ack_cancels_a_running_job(self):
        job = self.start("wait")
        self.assertEqual(self.post("/video/ack", {"job_id": job})[0], 200)
        time.sleep(.3)
        self.assertEqual(self.folders(), [])
        self.assertIn("cancelled", self.log.getvalue())
        self.assertTrue(self.bridge.slots["reel"].acquire(timeout=1))
        self.bridge.slots["reel"].release()

    def test_a_job_waits_for_its_provider_s_slot(self):
        first = self.start("wait")
        second = self.start()
        time.sleep(.2)
        self.assertEqual(self.status(second)[1], {"state": "running"})  # concurrency 1: waiting for the slot
        self.reel.release.set()
        self.assertEqual(self.wait(first)["state"], "done")
        self.assertEqual(self.wait(second)["state"], "done")

    def test_bad_requests(self):
        img = {"mime_type": "image/png", "data": PNG}
        good = {"provider": "reel", "prompt": "x", "aspect": "16:9", "duration_s": 5}
        for body in ({}, dict(good, provider="claude"), dict(good, provider="codex"), dict(good, provider=["reel"]),
                     dict(good, prompt=""), dict(good, prompt="x" * (common.VIDEO_PROMPT_MAX + 1)),
                     dict(good, aspect="4:5"), dict(good, duration_s=0), dict(good, duration_s=11),
                     dict(good, duration_s=5.5), dict(good, duration_s=True), dict(good, duration_s="5"),
                     {k: v for k, v in good.items() if k != "duration_s"}, dict(good, images=[img] * 4),
                     dict(good, images=[{"mime_type": "text/plain", "data": PNG}]), dict(good, timeout=0),
                     dict(good, timeout=float("nan"))):
            status, data = self.post("/video", body)
            self.assertEqual((status, json.loads(data)["error"]["code"]), (400, "bad_request"), body)
        for body in ({}, {"job_id": 3}, {"job_id": ""}):
            self.assertEqual(self.post("/video/status", body)[0], 400, body)
        self.assertEqual(self.post("/video/status", {"job_id": "never-made"})[0], 404)
        self.assertEqual(self.post("/video/status", {"job_id": "x"}, header=False)[0], 403)
        self.assertEqual(self.post("/video/result", None, method="GET")[0], 405)
        self.assertEqual((self.reel.seen, self.folders()), ([], []))
        # defaults: the provider's first aspect; the timeout capped by LOCAL_AI_MAX_VIDEO_TIMEOUT
        job = self.start(aspect=None, timeout=10 ** 6, images=None)
        self.wait(job)
        self.assertEqual((self.reel.seen[-1]["aspect"], self.reel.seen[-1]["timeout"]), ("16:9", 1800))

    def test_too_many_held_jobs_is_unavailable(self):
        from bridge import videos
        jobs = [self.start() for _ in range(videos.MAX_JOBS)]
        status, data = self.post("/video", {"provider": "reel", "prompt": "x", "duration_s": 5})
        self.assertEqual((status, json.loads(data)["error"]["code"]), (503, "unavailable"))
        self.post("/video/ack", {"job_id": jobs[0]})
        self.assertEqual(self.post("/video", {"provider": "reel", "prompt": "x", "duration_s": 5})[0], 200)


class NoVideoProvider(BridgeTest):
    def test_video_without_a_provider_that_makes_one(self):
        status, data = self.post("/video", {"provider": "codex", "prompt": "x", "duration_s": 5})
        error = json.loads(data)["error"]
        self.assertEqual((status, error["code"]), (400, "bad_request"))
        self.assertIn("provider must be one of grok", error["message"])
        self.assertEqual(self.post("/video/status", {"job_id": "x"})[0], 404)
        alone = Settings({}, providers={k: m for k, m in common.registry().items() if k in ("claude", "codex")})
        with self.assertRaisesRegex(common.BridgeError, "No video provider"):
            common.VideoRequest({"provider": "codex", "prompt": "x", "duration_s": 5}, alone)


def real_png(w, h):
    """A picture Pillow reads (the fakes' fixed bytes are no picture)."""
    import struct
    import zlib
    raw = b"".join(b"\x00" + b"\xc0\x40\x20" * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


TOOLS = [{"name": "create_post", "description": "Make a post.",
          "input_schema": {"type": "object", "properties": {"topic": {"type": "string"}}, "required": ["topic"]}}]
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}, "note": {"type": "string"},
                                           "tags": {"type": "array", "items": {"type": "string"}}},
          "required": ["title", "tags"]}


class Media(BridgeTest):
    """Helpers for /image and /video over HTTP."""

    def draw(self, **body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", "/image", body=json.dumps(body), headers={"X-Postory-Local-AI": "1"})
        resp = conn.getresponse()
        out = resp.status, resp.getheader("Content-Type"), resp.read()
        conn.close()
        return out

    def film(self, **body):
        status, data = self.post("/video", body)
        self.assertEqual(status, 200, data)
        job = json.loads(data)["job_id"]
        end = time.time() + 20
        while time.time() < end:
            state = json.loads(self.post("/video/status", {"job_id": job})[1])
            if state["state"] != "running":
                break
            time.sleep(.05)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", "/video/result", body=json.dumps({"job_id": job}), headers={"X-Postory-Local-AI": "1"})
        resp = conn.getresponse()
        clip = resp.read()
        conn.close()
        return state, resp.status, clip

    def size(self, png):
        return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


class Grok(Media):
    def sessions(self):
        root = os.path.join(self.auth["GROK_HOME"], "sessions")
        return os.listdir(root) if os.path.isdir(root) else []

    def test_status_reads_a_grok_com_login_only(self):
        self.assertEqual(self.post("/status", {"providers": ["grok"]})[1].count('"ready"'), 1)
        self.state({"grok_login_line": "You are logged in with an API key."})
        self.bridge.board.forget("grok")
        body = json.loads(self.post("/status", {"providers": ["grok"]})[1])
        self.assertEqual(body["providers"]["grok"]["state"], "logged_out")
        self.state({"grok_logged_in": False})
        self.bridge.board.forget("grok")
        body = json.loads(self.post("/status", {"providers": ["grok"]})[1])
        self.assertEqual(body["providers"]["grok"]["state"], "logged_out")

    def test_a_spent_token_is_renewed_by_the_status_check(self):
        self.state({"grok_expired": True})
        self.bridge.board.forget("grok")
        body = json.loads(self.post("/status", {"providers": ["grok"]})[1])
        self.assertEqual(body["providers"]["grok"]["state"], "ready")

    def test_a_tool_call_comes_back_through_the_envelope_with_every_other_tool_off(self):
        status, lines = self.generate(provider="grok", tier="chat", tools=TOOLS, messages=self.say("tool"))
        self.assertEqual(status, 200)
        done = lines[-1]
        self.assertEqual([(c["name"], c["args"]) for c in done["tool_calls"]], [("create_post", {"topic": "spring sale"})])
        self.assertEqual((done["model"], done["usage"]["input_tokens"], done["usage"]["cached_input_tokens"]),
                         ("grok-4.7", 5700, 2000))
        call = self.calls()[-1]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "todo_write")
        for flag in ("--no-memory", "--no-subagents", "--disable-web-search", "--verbatim"):
            self.assertIn(flag, argv)
        self.assertNotIn("--always-approve", argv)
        self.assertIn("# Answer format", call["system"])
        self.assertIn("create_post", call["system"])
        self.assertEqual(call["env"].get("GROK_HOME"), self.auth["GROK_HOME"])
        for key in list(API_KEYS) + ["CODEX_HOME", "CLAUDE_CONFIG_DIR", "LOCAL_AI_GEMINI_HOME"]:
            self.assertNotIn(key, call["env"])
        self.assertEqual(self.sessions(), [])  # the call's own session folder is gone

    def test_a_schema_answer_is_validated_and_nulls_dropped(self):
        status, lines = self.generate(provider="grok", tier="fast", output_schema=SCHEMA, messages=self.say("schema"))
        self.assertEqual(lines[-1]["structured"], {"title": "T", "tags": ["a"]})
        self.assertEqual(self.calls()[-1]["argv"][self.calls()[-1]["argv"].index("-m") + 1], "grok-4.7-build-fast")

    def test_any_other_tool_kills_the_run_before_it_acts(self):
        for scenario in ("shell", "readfile"):
            status, lines = self.generate(provider="grok", messages=self.say(scenario), timeout=20)
            self.assertEqual((lines[-1]["type"], lines[-1]["code"]), ("error", "failed"), scenario)
            self.assertIn("does not allow", lines[-1]["message"])
        # once more each, never a loop
        self.assertEqual([c["scenario"] for c in self.calls()], ["shell", "shell", "readfile", "readfile"])
        self.assertTrue(self.wait_dead(self.pid("child.pid")))

    def test_a_stray_tool_reach_is_run_once_more_and_answers(self):
        """Live 12-05: a no-tool skill-router call on Grok reached for a tool once and failed the clip it served."""
        status, lines = self.generate(provider="grok", messages=self.say("strayonce"), timeout=20)
        self.assertEqual(lines[-1]["type"], "done")
        self.assertEqual([c["scenario"] for c in self.calls()], ["strayonce", "strayonce"])

    def test_a_media_tool_given_a_file_outside_the_call_is_stopped(self):
        """--always-approve media tools read any path they are given; only this call's files pass."""
        status, kind, body = self.draw(provider="grok", prompt="SCENARIO:peek the hostname", aspect="1:1")
        error = json.loads(body)["error"]
        self.assertEqual(error["code"], "failed")
        self.assertIn("not part of this request", error["message"])

    def test_a_long_cyrillic_chat_with_a_picture_fits_one_argument(self):
        """ensure_ascii made each Cyrillic char 6 bytes, past Linux's 128 KiB one-argument cap."""
        photo = base64.b64encode(real_png(800, 600)).decode()
        status, lines = self.generate(provider="grok", messages=[{"role": "user", "parts": [
            {"type": "text", "text": "SCENARIO:text " + "привіт " * 5000},
            {"type": "image", "mime_type": "image/png", "data": photo}]}])
        self.assertEqual(lines[-1]["text"], "Hello")
        self.assertLess(max(len(a.encode()) for a in self.calls()[-1]["argv"]), 128 * 1024)

    def test_a_spent_plan_is_limited_not_a_plain_failure(self):
        """Live 12-05: grok's 402 "usage balance exhausted" read as "try again"; it is the plan's limit."""
        status, lines = self.generate(provider="grok", messages=self.say("spent"))
        self.assertEqual(lines[-1]["code"], "limited")

    def test_every_run_installs_the_fail_closed_tool_gate(self):
        """The stream guard sees a call only once it started; the PreToolUse gate decides first."""
        self.generate(provider="grok", messages=self.say("text"))
        hooks = json.loads(open(os.path.join(self.calls()[-1]["env"]["GROK_HOME"], "hooks", "postory-gate.json")).read())
        [hook] = hooks["hooks"]["PreToolUse"][0]["hooks"]
        self.assertTrue(hook["failClosed"])
        self.assertTrue(hook["command"].endswith("grok_gate.py"))

    def test_an_api_key_login_is_never_the_subscription(self):
        self.state({"grok_key_source": "api_key"})
        status, lines = self.generate(provider="grok", messages=self.say("text"))
        self.assertEqual(lines[-1]["code"], "logged_out")

    def test_pictures_in_a_chat_go_inline_shrunk_as_jpeg(self):
        photo = base64.b64encode(real_png(2400, 1600)).decode()
        status, lines = self.generate(provider="grok", messages=[{"role": "user", "parts": [
            {"type": "text", "text": "SCENARIO:text what is this"},
            {"type": "image", "mime_type": "image/png", "data": photo}]}])
        self.assertEqual(lines[-1]["text"], "Hello")
        call = self.calls()[-1]
        self.assertIn("--prompt-json", call["argv"])
        self.assertEqual(call["image_mimes"], ["image/jpeg"])
        self.assertLess(len(json.dumps(call["argv"])), 128 * 1024)

    def test_a_picture_is_read_from_the_tool_result_converted_to_png_and_its_folder_removed(self):
        status, kind, png = self.draw(provider="grok", prompt="SCENARIO:draw a lake", aspect="16:9")
        self.assertEqual((status, kind, self.size(png)), (200, "image/png", (64, 36)))
        call = self.calls()[-1]
        self.assertEqual(call["argv"][call["argv"].index("--tools") + 1], "image_gen,image_edit")
        self.assertIn("--always-approve", call["argv"])
        self.assertIn("Aspect ratio: 16:9", call["prompt"])
        self.assertEqual(self.sessions(), [])
        self.assertEqual(self.draw(provider="grok", prompt="x", aspect="4:5")[0], 400)

    def test_reference_photos_are_listed_by_path(self):
        status, _, _ = self.draw(provider="grok", prompt="SCENARIO:drawedit like this", aspect="1:1",
                                 images=[{"mime_type": "image/png", "data": PNG}])
        self.assertEqual(status, 200)
        self.assertIn("Reference photos:\n- ", self.calls()[-1]["prompt"])

    def test_a_file_outside_the_call_s_session_folder_is_never_read(self):
        status, kind, data = self.draw(provider="grok", prompt="SCENARIO:outside", aspect="1:1")
        self.assertEqual((status, json.loads(data)["error"]["code"]), (200, "failed"))

    def test_a_clip_is_kept_in_the_job_and_served(self):
        for scenario, refs in (("film", None), ("filmrefs", [{"mime_type": "image/png", "data": PNG}])):
            state, status, clip = self.film(provider="grok", prompt=f"SCENARIO:{scenario} waves", aspect="9:16",
                                            duration_s=6, images=refs)
            self.assertEqual((state["state"], status, clip[4:8]), ("done", 200, b"ftyp"), scenario)
            call = self.calls()[-1]
            self.assertEqual(call["argv"][call["argv"].index("--tools") + 1],
                             "image_gen,image_to_video,reference_to_video")
            self.assertIn("Duration: 6 seconds", call["prompt"])
            self.assertEqual(self.sessions(), [])
        status, data = self.post("/video", {"provider": "grok", "prompt": "x", "aspect": "9:16", "duration_s": 11})
        self.assertEqual(status, 400)

    def test_a_clip_starts_on_the_caller_s_opening_frame(self):
        frame = [{"mime_type": "image/png", "data": base64.b64encode(real_png(64, 64)).decode()}]
        state, status, clip = self.film(provider="grok", prompt="SCENARIO:filmframe the cat surfs", aspect="9:16",
                                        duration_s=6, images=frame, start_frame=True)
        self.assertEqual((state["state"], status, clip[4:8]), ("done", 200, b"ftyp"))
        prompt = self.calls()[-1]["prompt"]
        self.assertIn("Opening frame: ", prompt)
        self.assertEqual(len(self.calls()[-1]["images"]), 1)  # also shown inline: no file tool to look at it
        self.assertNotIn("Reference photos:", prompt)
        # Live 12-05: a clip from an opening frame first reached for another tool and failed in 2 s; run once more.
        state, status, clip = self.film(provider="grok", prompt="SCENARIO:stray-filmframe the cat surfs",
                                        aspect="9:16", duration_s=6, images=frame, start_frame=True)
        self.assertEqual((state["state"], status, clip[4:8]), ("done", 200, b"ftyp"))
        self.assertEqual([c["scenario"] for c in self.calls()][-2:], ["stray-filmframe", "stray-filmframe"])
        for bad in ({"start_frame": True}, {"start_frame": True, "images": frame * 2}, {"start_frame": "yes"}):
            status, _ = self.post("/video", {"provider": "grok", "prompt": "x", "aspect": "9:16", "duration_s": 6,
                                             **bad})
            self.assertEqual(status, 400, bad)


class Gemini(Media):
    def brains(self):
        root = os.path.join(self.auth["LOCAL_AI_GEMINI_HOME"], ".gemini", "antigravity-cli", "brain")
        return os.listdir(root) if os.path.isdir(root) else []

    def status_of(self):
        self.bridge.board.forget("gemini")
        return json.loads(self.post("/status", {"providers": ["gemini"]})[1])["providers"]["gemini"]

    def test_status_reads_login_and_the_weekly_limit(self):
        self.assertEqual(self.status_of()["state"], "ready")
        self.state({"gemini_limited": True})
        st = self.status_of()
        self.assertEqual((st["state"], st["resets_at"]), ("limited", "2099-01-01T00:00:00Z"))
        self.state({"gemini_logged_in": False})
        st = self.status_of()
        self.assertEqual(st["state"], "logged_out")

    def test_a_tool_call_comes_back_through_the_envelope_on_stdin_with_the_gate_installed(self):
        status, lines = self.generate(provider="gemini", system="Be Postory.", tools=TOOLS, messages=self.say("tool"))
        done = lines[-1]
        self.assertEqual([(c["name"], c["args"]) for c in done["tool_calls"]], [("create_post", {"topic": "spring sale"})])
        self.assertEqual((done["model"], done["usage"]["input_tokens"]), ("gemini-helium-medium", 11800))
        call = self.calls()[-1]
        self.assertIn("--json-schema", call["argv"])
        self.assertIn("tool_calls", call["schema"]["properties"])
        self.assertTrue(call["text"].startswith("# Instructions\n\nBe Postory."))
        self.assertIn(SECRET, call["text"])
        self.assertNotIn(SECRET, " ".join(call["argv"]))  # the turn goes on stdin, never in an argument
        self.assertEqual(call["env"]["HOME"], self.auth["LOCAL_AI_GEMINI_HOME"])
        for key in list(API_KEYS) + ["CODEX_HOME", "CLAUDE_CONFIG_DIR", "GROK_HOME"]:
            self.assertNotIn(key, call["env"])
        hooks = read(os.path.join(self.auth["LOCAL_AI_GEMINI_HOME"], ".gemini", "config", "hooks.json"))
        self.assertIn("agy_gate.py", hooks)
        self.assertEqual(self.brains(), [])

    def test_a_schema_answer_is_read_from_its_field(self):
        status, lines = self.generate(provider="gemini", output_schema=SCHEMA, messages=self.say("schema"))
        self.assertEqual(lines[-1]["structured"], {"title": "T", "tags": ["a"]})

    def test_an_empty_enum_value_never_reaches_agy(self):
        # 12-06: the post planner's Literal["", ...] length_counts failed every v1 turn on Gemini with
        # "function_declarations[...].enum[0]: cannot be empty".
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"],
                                           "counts": {"type": "string", "enum": ["", "words"], "default": ""}}}
        status, lines = self.generate(provider="gemini", output_schema=schema, messages=self.say("schema"))
        self.assertEqual(lines[-1]["structured"], {"title": "T", "tags": ["a"]})
        self.assertEqual(self.calls()[-1]["schema"]["properties"]["counts"]["enum"], ["words"])

    def test_the_gate_lets_a_chat_read_its_photo_and_nothing_else(self):
        status, lines = self.generate(provider="gemini", messages=[{"role": "user", "parts": [
            {"type": "text", "text": "SCENARIO:gate look"}, {"type": "image", "mime_type": "image/png", "data": PNG}]}])
        call = self.calls()[-1]
        self.assertEqual(call["decisions"], {"read_photo": "allow", "read_other": "deny", "run_command": "deny",
                                             "generate_image": "deny", "finish": "allow"})
        self.assertIn("image-1.png", call["cwd_files"])
        self.assertIn("view it with read_file", call["text"])

    def test_a_picture_is_found_in_the_turn_s_brain_folders_and_they_are_removed(self):
        status, kind, png = self.draw(provider="gemini", prompt="SCENARIO:draw an apple", aspect="3:4")
        self.assertEqual((status, kind, self.size(png)), (200, "image/png", (30, 40)))
        call = self.calls()[-1]
        self.assertEqual(call["gate"], {"read": [], "tools": ["generate_image", "invoke_subagent", "manage_subagents", "send_message"]})
        self.assertEqual(self.brains(), [])
        status, kind, data = self.draw(provider="gemini", prompt="SCENARIO:nodraw", aspect="1:1")
        self.assertEqual((status, json.loads(data)["error"]["code"]), (200, "failed"))
        self.assertEqual(self.draw(provider="gemini", prompt="x", aspect="4:5")[0], 400)

    def test_the_image_gate_allows_the_image_tool_and_the_reference_photos_only(self):
        self.draw(provider="gemini", prompt="SCENARIO:gate like this", aspect="1:1",
                  images=[{"mime_type": "image/png", "data": PNG}])
        call = self.calls()[-1]
        self.assertEqual(call["decisions"], {"read_photo": "allow", "read_other": "deny", "run_command": "deny",
                                             "generate_image": "allow", "finish": "allow"})

    def test_a_writer_s_model_refused_before_its_turn_is_retried_then_helium_writes(self):
        # 12-11: on a fresh Google AI Pro login Neon and Carbon were refused (404, no turn) on about half the calls.
        self.state({"gemini_refuse": {"gemini-4-carbon-medium": 2}})
        status, lines = self.generate(provider="gemini", tier="writing", writer="carbon", messages=self.say("text"))
        self.assertEqual((lines[-1]["text"], lines[-1]["model"]), ("Hello", "gemini-4-carbon-medium"))
        models = [c["argv"][c["argv"].index("--model") + 1] for c in self.calls()[-3:]]
        self.assertEqual(models, ["gemini-4-carbon-medium"] * 3)
        self.state({"gemini_refuse": {"gemini-4-neon-medium": 9}})
        status, lines = self.generate(provider="gemini", tier="writing", writer="neon", messages=self.say("text"))
        self.assertEqual((lines[-1]["text"], lines[-1]["model"]), ("Hello", "gemini-helium-medium"))
        models = [c["argv"][c["argv"].index("--model") + 1] for c in self.calls()[-4:]]
        self.assertEqual(models, ["gemini-4-neon-medium"] * 3 + ["gemini-helium-medium"])
        self.assertEqual(self.brains(), [])
        status, lines = self.generate(provider="gemini", tier="chat", writer="neon", messages=self.say("text"))
        self.assertEqual(lines[-1]["model"], "gemini-helium-medium")  # refused again: the chat goes on Helium
        self.state({})
        status, lines = self.generate(provider="gemini", tier="chat", writer="neon", messages=self.say("text"))
        self.assertEqual(lines[-1]["model"], "gemini-4-neon-medium")

    def test_a_failed_turn_is_told_apart_by_a_fresh_status(self):
        status, lines = self.generate(provider="gemini", messages=self.say("error"))
        self.assertEqual((lines[-1]["code"], lines[-1]["message"]), ("failed", "upstream 500"))
        self.state({"gemini_logged_in": False})
        self.bridge.board.forget("gemini")
        status, lines = self.generate(provider="gemini", messages=self.say("text"))
        self.assertEqual(lines[-1]["code"], "logged_out")


class Gate(unittest.TestCase):
    def test_anything_unexpected_is_a_deny(self):
        from bridge import agy_gate
        self.assertFalse(agy_gate.decide({}))
        self.assertFalse(agy_gate.decide({"toolCall": {"name": "run_command"}, "cwd": "relative"}))
        self.assertFalse(agy_gate.decide({"toolCall": {"name": "run_command"}, "cwd": tempfile.gettempdir()}))
        self.assertTrue(agy_gate.decide({"toolCall": {"name": "finish"}}))


class Busy(BridgeTest):
    concurrency = "1"

    def test_concurrency_is_limited(self):
        first = threading.Thread(target=self.generate, kwargs={"provider": "claude", "timeout": 4,
                                                               "messages": self.say("hang")})
        first.start()
        self.pid("cli.pid")
        _, lines = self.generate(provider="claude", timeout=1, messages=self.say("text"))
        self.assertEqual((lines[-1]["type"], lines[-1]["code"]), ("error", "unavailable"))
        first.join()


class Schemas(unittest.TestCase):
    def test_strict(self):
        s, wrapped = strict_schema({"type": "object", "properties": {
            "a": {"type": "string", "default": "x"}, "b": {"$ref": "#/$defs/B"},
            "c": {"type": "string", "enum": ["x", "y"]}}, "required": ["a"],
            "$defs": {"B": {"type": "object", "properties": {"z": {"type": "integer"}}}}})
        self.assertFalse(wrapped)
        self.assertNotIn("default", s["properties"]["a"])
        self.assertEqual(s["properties"]["b"], {"anyOf": [{"$ref": "#/$defs/B"}, {"type": "null"}]})
        self.assertEqual(s["properties"]["c"]["enum"], ["x", "y", None])
        self.assertEqual(s["$defs"]["B"]["required"], ["z"])
        self.assertFalse(s["$defs"]["B"]["additionalProperties"])

    def test_free_map_is_not_strict(self):
        with self.assertRaises(NotStrict):
            strict_schema({"type": "object", "additionalProperties": {"type": "string"}})

    def test_array_root_is_wrapped(self):
        s, wrapped = strict_schema({"type": "array", "items": {"type": "string"}})
        self.assertTrue(wrapped)
        self.assertEqual(s["required"], ["value"])

    def test_drop_null_optionals(self):
        schema = {"type": "object", "properties": {"a": {"type": "string"}, "b": {"$ref": "#/$defs/B"}},
                  "required": ["a"], "$defs": {"B": {"type": "object", "properties": {"z": {"type": "integer"}}}}}
        self.assertEqual(drop_null_optionals({"a": None, "b": {"z": None}}, schema), {"a": None, "b": {}})

    def test_parse_json_text(self):
        self.assertEqual(common.parse_json_text('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(common.parse_json_text('Here: {"a": 1} done'), {"a": 1})


if __name__ == "__main__":
    unittest.main()
