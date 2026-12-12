"""Machine planning and detection (no network needed except the local router test)."""

import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aah import detect  # noqa: E402

# Dan's RavensNest: 6 P-cores with hyperthreading (CPUs 0-11) + 8 E-cores (12-19)
RAVENSNEST = {"cpus": [{"cpu": c, "core": c // 2 if c < 12 else c - 6,
                        "maxmhz": "4600.0" if c < 12 else "3500.0"} for c in range(20)]}
PLAIN_8 = {"cpus": [{"cpu": c, "core": c, "maxmhz": "4000.0"} for c in range(8)]}


class PlanTest(unittest.TestCase):
    def test_hybrid_cpu(self):
        p = detect.cpu_plan(detect.parse_lscpu(RAVENSNEST))
        self.assertEqual(p, {"pool_cpus": "6-19", "llm_cpus": "6-11", "agent_cpus": "12-19",
                             "pool_cpu_quota": "1000%"})

    def test_plain_cpu(self):
        p = detect.cpu_plan(detect.parse_lscpu(PLAIN_8))
        self.assertEqual((p["llm_cpus"], p["agent_cpus"], p["pool_cpus"]), ("2-3", "4-7", "2-7"))
        self.assertEqual(p["pool_cpu_quota"], "400%")

    def test_tiny_machine_shares(self):
        p = detect.cpu_plan(detect.parse_lscpu({"cpus": [{"cpu": 0, "core": 0, "maxmhz": None},
                                                         {"cpu": 1, "core": 1, "maxmhz": None}]}))
        self.assertTrue(p["agent_cpus"])

    def test_model_fits_vram(self):
        self.assertEqual(detect.model_plan(16384), {"model": "qwen3:8b", "num_parallel": 2})
        self.assertEqual(detect.model_plan(8192)["num_parallel"], 1)
        self.assertEqual(detect.model_plan(0)["model"], "qwen3:4b")

    def test_lscpu_parseable_output(self):
        text = "# comment\n0,0,4600.0000\n1,0,4600.0000\n2,1,3500.0000\n3,2,\n"
        rows = detect.parse_lscpu_p(text)
        self.assertEqual([r["core"] for r in rows], [0, 0, 1, 2])
        self.assertEqual(rows[3]["maxmhz"], 0.0)

    def test_ranges(self):
        self.assertEqual(detect._ranges([0, 1, 2, 5, 7, 8]), "0-2,5,7-8")


class RouterTest(unittest.TestCase):
    def test_finds_a_router_and_its_hub(self):
        try:
            import zenoh
        except ImportError:
            self.skipTest("needs eclipse-zenoh")
        cfg = zenoh.Config()
        cfg.insert_json5("mode", '"router"')
        cfg.insert_json5("listen/endpoints", '["tcp/127.0.0.1:7463"]')
        router = zenoh.open(cfg)
        try:
            time.sleep(1)
            self.assertIn("tcp/127.0.0.1:7463", detect.routers(timeout=3))
            self.assertFalse(detect.sah_on("tcp/127.0.0.1:7463", timeout=1))   # no hub there
            q = router.declare_queryable("sah/stt-tts/directory",
                                         lambda query: query.reply(query.key_expr, json.dumps({"apps": []})))
            time.sleep(0.3)
            self.assertTrue(detect.sah_on("tcp/127.0.0.1:7463"))
            q.undeclare()
        finally:
            router.close()


if __name__ == "__main__":
    unittest.main()
