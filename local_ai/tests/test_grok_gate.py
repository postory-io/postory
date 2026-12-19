"""grok's PreToolUse gate (bridge/grok_gate.py): every tool call decided before it runs."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from bridge import grok_gate  # noqa: E402

GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bridge", "grok_gate.py")


class GrokGate(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.home = os.path.join(self.root, "grok")
        self.work = os.path.join(self.root, "ai-bridge-x")
        self.cwd = os.path.join(self.work, "cwd")
        self.session = os.path.join(self.home, "sessions", urllib.parse.quote(self.cwd, safe=""), "s1", "images")
        os.makedirs(self.cwd)
        os.makedirs(self.session)
        self.frame = os.path.join(self.work, "opening-frame.png")
        self.drawn = os.path.join(self.session, "1.jpg")
        self.other = os.path.join(self.home, "sessions", "elsewhere.jpg")
        for path in (self.frame, self.drawn, self.other):
            open(path, "wb").close()

    def decide(self, name, args, **extra):
        return grok_gate.decide({"toolName": name, "toolInput": args, "cwd": self.cwd, **extra}, self.home)

    def test_this_calls_own_pictures_pass(self):
        self.assertTrue(self.decide("image_to_video", {"image": self.frame, "duration": 6})[0])
        self.assertTrue(self.decide("reference_to_video", {"images": [self.frame, self.drawn],
                                                           "keyframes": [{"image": self.drawn}]})[0])
        self.assertTrue(self.decide("image_gen", {"prompt": "a cat"})[0])

    def test_another_path_a_url_or_an_escape_is_denied(self):
        for image in (self.other, "/auth/codex/auth.json", "https://example.com/a.png", "relative.png",
                      os.path.join(self.work, "..", "grok", "sessions", "elsewhere.jpg")):
            self.assertFalse(self.decide("image_edit", {"image": image})[0], image)
        link = os.path.join(self.work, "link.png")
        os.symlink(self.other, link)
        self.assertFalse(self.decide("image_edit", {"image": link})[0])

    def test_a_tool_never_given_or_an_unreadable_input_is_denied(self):
        self.assertFalse(self.decide("read_file", {"path": self.frame})[0])
        self.assertFalse(self.decide("run_terminal_command", {"command": "cat /auth/codex/auth.json"})[0])
        self.assertFalse(self.decide("image_edit", {"image": self.frame}, toolInputTruncated=True)[0])

    def test_the_hook_answers_grok_and_denies_what_it_cannot_read(self):
        def run(stdin):
            out = subprocess.run([sys.executable, GATE], input=stdin, capture_output=True, text=True,
                                 env={"GROK_HOME": self.home}, timeout=20)
            return json.loads(out.stdout)["decision"]

        ok = {"toolName": "image_to_video", "toolInput": {"image": self.frame}, "cwd": self.cwd}
        self.assertEqual(run(json.dumps(ok) + "\n"), "allow")
        self.assertEqual(run(json.dumps({**ok, "toolInput": {"image": self.other}}) + "\n"), "deny")
        self.assertEqual(run("not json\n"), "deny")


if __name__ == "__main__":
    unittest.main()
