"""The hub's API, driving the real sah-agents CLI (sibling checkout) on a temporary config.

Set AAH_TEST_SAH_AGENTS to the sah-agents checkout if it isn't ../sah-agents; skipped
when it can't be found.
"""

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SA = Path(os.environ.get("AAH_TEST_SAH_AGENTS", ROOT.parent / "sah-agents"))


@unittest.skipUnless((SA / "sah_agents").is_dir(), "needs the sah-agents checkout")
class HubTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        t = cls.tmp
        (t / "guide").mkdir()
        (t / "inbox").mkdir()
        (t / "state").mkdir()
        (t / "config.toml").write_text(
            f'[service]\nagents_dir = "{t}/agents.d"\ninbox = "{t}/inbox"\n'
            f'[guide]\ndir = "{t}/guide"\n')
        wrapper = t / "sah-agents"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m sah_agents "$@"\n')
        wrapper.chmod(0o755)
        os.environ.update({
            "AAH_SAH_AGENTS": str(wrapper), "PYTHONPATH": str(SA), "SAH_AGENTS_CONFIG": str(t / "config.toml"),
            "SAH_AGENTS_SYSTEMCTL": str(SA / "tests/fake_systemctl"), "FAKE_LOG": str(t / "log"),
            "FAKE_STATE": str(t / "state"), "FAKE_UNITS": "", "XDG_CONFIG_HOME": str(t / "xdg")})
        from aah.hub import server
        cls.server_mod = server
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        cls.srv.RequestHandlerClass.port = cls.port
        cls.key = server.key()
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None, raw=None, key=True, host=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method)
        if key:
            req.add_header("X-AAH-Key", self.key if key is True else key)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def j(self, *a, **k):
        status, body = self.call(*a, **k)
        return status, json.loads(body)

    def test_page_and_guards(self):
        status, body = self.call("GET", "/", key=False)
        self.assertEqual(status, 200)
        self.assertIn(b"Agents-At-Home", body)
        self.assertEqual(self.call("GET", "/api/state", key=False)[0], 401)
        self.assertEqual(self.call("GET", "/api/state", key="wrong")[0], 401)
        self.assertEqual(self.call("GET", "/api/state", host="evil.example:80")[0], 421)
        self.assertEqual(os.stat(self.tmp / "xdg/agents-at-home/hub-key").st_mode & 0o777, 0o600)

    def test_state(self):
        status, s = self.j("GET", "/api/state")
        self.assertEqual(status, 200, s)
        self.assertIn("simon", [a["name"] for a in s["agents"]])
        self.assertIn("dbbuilder", s["packs"])

    def test_define_enable_delete(self):
        d = {"name": "eitri", "description": "Builder", "role": "Your role: builder.",
             "packs": ["dbbuilder"], "pack": {"dbbuilder": {"targets": ["local"]}}, "enable": True}
        status, r = self.j("POST", "/api/agents", d)
        self.assertTrue(r["ok"], r)
        s = self.j("GET", "/api/state")[1]
        eitri = next(a for a in s["agents"] if a["name"] == "eitri")
        self.assertTrue(eitri["enabled"])
        self.assertEqual(eitri["definition"]["pack"]["dbbuilder"]["targets"], ["local"])
        r = self.j("POST", "/api/agents/eitri/profile", {"key": "memory", "value": "2G"})[1]
        self.assertTrue(r["ok"], r)
        r = self.j("POST", "/api/agents", {**d, "packs": ["nope"]})[1]
        self.assertFalse(r["ok"])
        self.assertEqual(self.j("DELETE", "/api/agents/eitri")[1]["ok"], True)
        s = self.j("GET", "/api/state")[1]
        self.assertNotIn("eitri", [a["name"] for a in s["agents"]])
        self.assertEqual(s["config"]["service"]["agents"], ["simon"])

    def test_config_and_connections(self):
        r = self.j("POST", "/api/config", {"key": "db.connections.eitri_local",
                                           "value": "host=localhost dbname=postgres user=eitri"})[1]
        self.assertTrue(r["ok"], r)
        s = self.j("GET", "/api/state")[1]
        self.assertIn("eitri_local", s["config"]["db"]["connections"])
        self.assertEqual(self.j("POST", "/api/config", {"key": "x;rm", "value": "1"})[0], 400)

    def test_guide(self):
        self.assertTrue(self.j("PUT", "/api/guide/morals.md", {"text": "Do not commit crime.\n"})[1]["ok"])
        self.assertEqual(self.j("GET", "/api/guide/morals.md")[1]["text"], "Do not commit crime.\n")
        self.assertEqual(self.j("GET", "/api/guide/..%2Fconfig.toml")[0], 400)

    def test_inbox(self):
        status, r = self.j("PUT", "/api/inbox/people.csv", raw=b"id,name\n1,Ada\n")
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.tmp / "inbox/people.csv").read_text(), "id,name\n1,Ada\n")
        self.assertEqual(self.j("PUT", "/api/inbox/..%2Fevil", raw=b"x")[0], 400)
        self.assertEqual(self.j("PUT", "/api/inbox/.hidden", raw=b"x")[0], 400)
        self.assertTrue(self.j("DELETE", "/api/inbox/people.csv")[1]["ok"])

    def test_logs_only_known_units(self):
        self.assertEqual(self.j("GET", "/api/logs?unit=sshd.service")[0], 400)


if __name__ == "__main__":
    unittest.main()
