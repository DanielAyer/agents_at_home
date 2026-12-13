"""The installer's questions (with a scripted whiptail) and its plan (--dry-run)."""

import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class InstallerTest(unittest.TestCase):
    def run_installer(self, answers, *args, routers="", sah="no", yesno="0"):
        tmp = tempfile.mkdtemp()
        ans = Path(tmp, "wt_answers")
        ans.write_text("\n".join(answers) + "\n")
        env = dict(os.environ, AAH_PY=sys.executable, AAH_WHIPTAIL=str(ROOT / "tests/fake_whiptail"),
                   FAKE_WT_ANSWERS=str(ans), FAKE_WT_LOG=str(Path(tmp, "wt_log")), FAKE_WT_YESNO=yesno,
                   AAH_FAKE_ROUTERS=routers, AAH_FAKE_SAH=sah, XDG_CONFIG_HOME=tmp,
                   AAH_SRC=str(Path(tmp, "src")), HOME=tmp)
        p = subprocess.run([str(ROOT / "install.sh"), *args], env=env, capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        saved = Path(tmp, "agents-at-home", "answers.env")
        values = {}
        if saved.exists():
            for line in saved.read_text().splitlines():
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    values[k] = shlex.split(v)[0] if v else ""
        log = Path(tmp, "wt_log")
        return p.stdout, values, log.read_text() if log.exists() else "", saved

    def test_eiosm_defaults(self):
        out, v, log, _ = self.run_installer(
            ["EIOSM", "Dan", "install", "voice", "install", "qwen3:8b", "ondemand"], "--ask-only")
        self.assertEqual((v["MODE"], v["NAME"], v["TRUNK"], v["ENDPOINT"]),
                         ("EIOSM", "Dan", "install", "tcp/localhost:7447"))
        self.assertEqual((v["SPEECH"], v["SAH"], v["LLM"], v["LLM_MODEL"], v["DB"]),
                         ("voice", "install", "install", "qwen3:8b", "install"))
        self.assertIn("Install Zenoh on this machine", log)
        self.assertIn("Manually enter a router address", log)
        self.assertIn("Answers saved; nothing installed", out)

    def test_dn_detected_router_existing_sah_and_api(self):
        out, v, log, _ = self.run_installer(
            ["DN", "Dan", "tcp/192.168.20.3:7447", "voice", "existing", "openai",
             "http://192.168.20.3:8080/v1", "my-model", "sk-secret", "dsn",
             "postgresql://agents@nidavellir/agents", "boot"],
            "--ask-only", routers="tcp/192.168.20.3:7447", sah="yes")
        self.assertIn("tcp/192.168.20.3:7447 Zenoh router found on the network", log)
        self.assertIn("--default-item tcp/192.168.20.3:7447", log)        # DN: detected first
        self.assertEqual((v["TRUNK"], v["SAH"], v["LLM"], v["LLM_URL"], v["LLM_MODEL"]),
                         ("tcp/192.168.20.3:7447", "existing", "openai",
                          "http://192.168.20.3:8080/v1", "my-model"))
        self.assertEqual(v["DB_DSN"], "postgresql://agents@nidavellir/agents")
        self.assertEqual(v["STARTUP"], "boot")
        key = Path(v["LLM_KEY_FILE"])
        self.assertEqual(key.read_text().strip(), "sk-secret")
        self.assertEqual(oct(key.stat().st_mode & 0o777), "0o600")
        self.assertNotIn("sk-secret", Path(key.parent, "answers.env").read_text())

    def test_manual_router_and_coming_later_choices(self):
        out, v, log, _ = self.run_installer(
            ["ADI", "DN", "", "manual", "tcp/10.0.0.5:7447", "manual", "voice",
             "ollama", "http://10.0.0.5:11434", "qwen3:8b", "install", "ondemand"], "--ask-only")
        self.assertIn("ADI isn't built yet", log)
        self.assertIn("Manual Input Mode isn't built yet", log)
        self.assertEqual((v["MODE"], v["NAME"], v["ENDPOINT"], v["LLM"], v["LLM_URL"]),
                         ("DN", "user", "tcp/10.0.0.5:7447", "ollama", "http://10.0.0.5:11434"))

    def test_declining_saves_nothing(self):
        out, v, log, saved = self.run_installer(
            ["EIOSM", "Dan", "install", "voice", "install", "qwen3:8b", "ondemand"], yesno="1")
        self.assertIn("Nothing installed", out)
        self.assertFalse(saved.exists())

    def test_dry_run_eiosm_plan(self):
        _, v, _, saved = self.run_installer(
            ["EIOSM", "Dan", "install", "voice", "install", "qwen3:8b", "ondemand"], "--ask-only")
        out, *_ = self.run_installer([], "--answers", str(saved), "--dry-run")
        self.assertIn("config add service.extra_units aah-hub.service", out)
        self.assertIn("(write /etc/systemd/system/aah-hub.service)", out)
        for step in ["sudo apt-get install -y git python3-venv nftables postgresql",
                     "sudo apt-get install -y zenohd",
                     "sudo systemctl enable --now zenohd.service",
                     "stt-tts/install.sh --cli --yes",
                     "bin/sah config set zenoh.connect tcp/localhost:7447",
                     "switchboard-at-home/install.sh --service",
                     "curl -fsSL https://ollama.com/install.sh | sh",
                     "bin/sah-agents config set user.name Dan",
                     "bin/sah-agents config add service.agents simon",
                     "bin/sah-agents config set service.autostart false",
                     "bin/sah-agents config set ollama.model qwen3:8b",
                     "sah-agents/install.sh --service",
                     "bin/sah-agents ollama pull qwen3:8b"]:
            self.assertIn(step, out)
        # order: trunk before the voice loop before the agents before the pull
        idx = [out.index(s) for s in ("zenohd.service", "sah config set", "sah-agents/install.sh --service",
                                      "ollama pull")]
        self.assertEqual(idx, sorted(idx))

    def test_dry_run_dn_uses_existing_pieces(self):
        _, v, _, saved = self.run_installer(
            ["DN", "Dan", "tcp/192.168.20.3:7447", "voice", "existing", "ollama",
             "http://192.168.20.3:11434", "qwen3:8b", "install", "boot"],
            "--ask-only", routers="tcp/192.168.20.3:7447", sah="yes")
        out, *_ = self.run_installer([], "--answers", str(saved), "--dry-run")
        self.assertNotIn("zenohd", out)
        self.assertNotIn("stt-tts/install.sh", out)
        self.assertNotIn("ollama.com/install.sh", out)
        self.assertNotIn("ollama pull", out)
        self.assertIn("config set zenoh.connect tcp/192.168.20.3:7447", out)
        self.assertIn("config set ollama.base_url http://192.168.20.3:11434", out)
        self.assertIn("config set service.autostart true", out)


if __name__ == "__main__":
    unittest.main()
