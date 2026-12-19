"""The app's sign-in over HTTP with the fake CLIs: each provider's flow, and that a sign-in that does not finish
keeps the login there was."""
import json
import os
import stat
import time
import unittest

from test_bridge import BridgeTest, read  # noqa: E402 (test_bridge puts local_ai on the path)

CODEX_URL = "https://auth.openai.com/codex/device"


class SigninTest(BridgeTest):
    def login(self, route, provider, **body):
        status, data = self.post(route, dict(body, provider=provider))
        return status, json.loads(data)

    def until(self, provider, *states):
        for _ in range(200):
            view = self.login("/login/status", provider)[1]
            if view["state"] in states:
                return view
            time.sleep(.05)
        self.fail(f"{provider} stayed {view}")

    def put(self, variable, path, text):
        target = os.path.join(self.auth[variable], path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w") as f:
            f.write(text)
        return target

    def test_a_pasted_code_signs_claude_in_once_and_is_never_logged(self):
        self.state({"claude_logged_in": False})
        self.assertEqual(self.login("/login", "claude")[0], 200)
        view = self.until("claude", "waiting")
        self.assertEqual(view["url"], "https://claude.ai/oauth/authorize?code=true&state=fake-state")
        self.assertTrue(view["needs_code"])
        self.assertEqual(self.login("/login/code", "claude", code="two words")[0], 400)
        status, sent = self.login("/login/code", "claude", code=" good-code ")
        self.assertEqual((status, sent["needs_code"]), (200, False))
        self.assertEqual(self.login("/login/code", "claude", code="good-code")[0], 400)
        self.until("claude", "done")
        self.assertEqual(json.loads(self.post("/status", {"providers": ["claude"]})[1])["providers"]["claude"]["state"], "ready")
        self.assertNotIn("good-code", self.log.getvalue())
        self.assertNotIn("fake-state", self.log.getvalue())

    def test_a_refused_code_says_so(self):
        for provider in ("claude", "gemini"):
            self.login("/login", provider)
            self.until(provider, "waiting")
            self.login("/login/code", provider, code="bad-code")
            self.assertEqual(self.until(provider, "failed", "done")["reason"], "code_rejected", provider)

    def test_codex_signs_in_aside_so_the_old_login_survives_until_the_new_one(self):
        auth = self.put("CODEX_HOME", "auth.json", "old-login")
        self.login("/login", "codex")
        view = self.until("codex", "waiting")
        self.assertEqual((view["url"], view["code"], view["needs_code"]), (CODEX_URL, "ABCD-12345", False))
        self.assertEqual(self.login("/login/cancel", "codex")[1]["state"], "idle")
        self.assertEqual(read(auth), "old-login")
        self.login("/login", "codex")
        self.until("codex", "waiting")
        self.state({"approve": True})
        self.until("codex", "done")
        self.assertEqual(read(auth), "new-login")
        self.assertEqual(stat.S_IMODE(os.stat(auth).st_mode), 0o600)
        self.assertNotIn("ABCD-12345", self.log.getvalue())

    def test_grok_shows_its_code_and_finishes_on_the_page(self):
        self.state({"grok_logged_in": False})
        self.login("/login", "grok")
        view = self.until("grok", "waiting")
        self.assertEqual((view["url"], view["code"]), ("https://accounts.x.ai/oauth2/device?user_code=WXYZ-9876", "WXYZ-9876"))
        self.state({"approve": True})
        self.until("grok", "done")

    def test_gemini_takes_the_code_in_a_home_of_its_own_and_keeps_only_the_token(self):
        token = self.put("LOCAL_AI_GEMINI_HOME", ".gemini/antigravity-cli/antigravity-oauth-token", "old-token")
        self.login("/login", "gemini")
        view = self.until("gemini", "waiting", "failed")
        self.assertEqual((view["state"], view["url"]), ("waiting", "https://accounts.google.com/o/oauth2/auth?client_id=fake&state=s"))
        self.assertEqual(read(token), "old-token")
        self.login("/login/code", "gemini", code="good-code")
        self.until("gemini", "done")
        self.assertEqual(read(token), "new-token")

    def state_of(self, provider):
        return json.loads(self.post("/status", {"providers": [provider]})[1])["providers"][provider]["state"]

    def test_each_cli_signs_out_with_its_own_logout(self):
        for provider in ("claude", "codex", "grok"):
            self.assertEqual(self.state_of(provider), "ready", provider)
            status, view = self.login("/logout", provider)
            self.assertEqual((status, view["state"], view["reason"]), (200, "idle", None), provider)
            self.assertEqual(self.state_of(provider), "logged_out", provider)

    def test_gemini_signs_out_by_dropping_its_token(self):
        self.state({"gemini_reads_token": True})
        token = self.put("LOCAL_AI_GEMINI_HOME", ".gemini/antigravity-cli/antigravity-oauth-token", "old-token")
        self.assertEqual(self.state_of("gemini"), "ready")
        self.assertEqual(self.login("/logout", "gemini")[1]["state"], "idle")
        self.assertFalse(os.path.exists(token))
        self.assertEqual(self.state_of("gemini"), "logged_out")
        self.assertEqual(self.login("/logout", "gemini")[1]["state"], "idle")  # logged out already

    def test_a_logout_that_changes_nothing_fails_and_stops_a_sign_in(self):
        self.state({"logout_fails": True})
        view = self.login("/logout", "claude")[1]
        self.assertEqual((view["state"], view["reason"]), ("failed", "failed"))
        self.login("/login", "grok")
        self.until("grok", "waiting")
        self.state({"logout_fails": False})
        self.assertEqual(self.login("/logout", "grok")[1]["state"], "idle")
        self.assertEqual(self.login("/login/status", "grok")[1]["state"], "idle")
        os.remove(os.path.join(self.dir, "claude"))
        self.assertEqual(self.login("/logout", "claude")[1]["reason"], "unavailable")
        self.assertEqual(self.login("/logout", "unknown")[0], 400)
        self.assertEqual(self.post("/logout", {"provider": "claude"}, header=False)[0], 403)

    def test_a_sign_in_left_alone_expires_and_a_missing_cli_is_unavailable(self):
        self.bridge.signins.lifetime = .5
        self.login("/login", "grok")
        self.assertEqual(self.until("grok", "failed")["reason"], "expired")
        os.remove(os.path.join(self.dir, "claude"))
        self.login("/login", "claude")
        self.assertEqual(self.until("claude", "failed")["reason"], "unavailable")

    def test_only_a_known_provider_with_the_bridge_header(self):
        self.assertEqual(self.login("/login", "unknown")[0], 400)
        self.assertEqual(self.post("/login", {"provider": "claude"}, header=False)[0], 403)
        self.assertEqual(self.login("/login/code", "claude", code="good-code")[0], 400)  # nothing waits


del BridgeTest  # its own tests run from test_bridge

if __name__ == "__main__":
    unittest.main()
