"""What's already on this machine and network, and a resource plan for it.

    python3 -m aah routers            Zenoh routers found (one endpoint per line)
    python3 -m aah sah ENDPOINT       "yes" if a switchboard-at-home hub answers there
    python3 -m aah ollama URL         "yes" if an Ollama server answers there
    python3 -m aah plan               shell assignments: CPU pool, memory, model, slots

Everything here only looks; nothing is changed.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request

# --- Zenoh --------------------------------------------------------------------------


def _port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def routers(timeout: float = 3.0) -> list[str]:
    """Zenoh routers: a local one on 7447, plus any that answer multicast scouting."""
    found: list[str] = []
    if _port_open("127.0.0.1", 7447):
        found.append("tcp/localhost:7447")
    try:
        import zenoh
    except ImportError:
        return found
    scout = zenoh.scout(what="router")
    start = time.monotonic()
    try:
        while time.monotonic() - start < timeout:
            hello = scout.try_recv()
            if hello is None:
                time.sleep(0.1)
                continue
            for loc in hello.locators:
                loc = str(loc)
                if loc.startswith("tcp/") and "[" not in loc and loc not in found:
                    found.append(loc)
    finally:
        scout.stop()
    local = {"tcp/127.0.0.1:7447", "tcp/localhost:7447"}
    if "tcp/localhost:7447" in found:                     # don't list the same router twice
        found = [f for f in found if f == "tcp/localhost:7447" or f not in local]
    return found


def sah_on(endpoint: str, prefix: str = "sah", timeout: float = 3.0) -> bool:
    """Does a switchboard-at-home hub answer its directory query on this router?"""
    try:
        import zenoh
    except ImportError:
        return False
    cfg = zenoh.Config()
    cfg.insert_json5("mode", '"client"')
    cfg.insert_json5("connect/endpoints", json.dumps([endpoint]))
    cfg.insert_json5("scouting/multicast/enabled", "false")
    try:
        session = zenoh.open(cfg)
    except Exception:  # noqa: BLE001
        return False
    try:
        for reply in session.get(f"{prefix}/stt-tts/directory", timeout=timeout):
            if reply.ok is not None:
                return True
        return False
    finally:
        session.close()


def ollama_at(url: str, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


# --- the machine -----------------------------------------------------------------------


def cpus() -> list[dict]:
    """[{"cpu": 0, "core": 0, "maxmhz": 4600.0}, ...] from lscpu's parseable output
    (its --json output isn't valid JSON when a value is unknown)."""
    out = subprocess.run(["lscpu", "-p=CPU,CORE,MAXMHZ"], capture_output=True, text=True,
                         check=True).stdout
    return parse_lscpu_p(out)


def parse_lscpu_p(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cpu, core, mhz = (line.split(",") + ["", ""])[:3]
        rows.append({"cpu": int(cpu), "core": int(core or cpu),
                     "maxmhz": float(mhz) if mhz.strip() not in ("", "-") else 0.0})
    return sorted(rows, key=lambda r: r["cpu"])


def parse_lscpu(data: dict) -> list[dict]:
    rows = []
    for row in data.get("cpus", []):
        mhz = row.get("maxmhz")
        rows.append({"cpu": int(row["cpu"]), "core": int(row["core"]),
                     "maxmhz": float(mhz) if mhz not in (None, "-") else 0.0})
    return sorted(rows, key=lambda r: r["cpu"])


def _ranges(nums: list[int]) -> str:
    nums = sorted(nums)
    out, start = [], None
    for i, n in enumerate(nums):
        if start is None:
            start = n
        if i == len(nums) - 1 or nums[i + 1] != n + 1:
            out.append(str(start) if start == n else f"{start}-{n}")
            start = None
    return ",".join(out)


def cpu_plan(rows: list[dict]) -> dict:
    """Split the CPUs: some stay yours, the rest form the agent pool.

    Hybrid CPUs (performance + efficiency cores): agents get the E-cores, Ollama
    the second half of the P-cores, you keep the first half. Otherwise: you keep
    the first third, Ollama the middle third, agents the last third. The pool may
    use half of all CPU time.
    """
    by_core: dict[int, list[int]] = {}
    for r in rows:
        by_core.setdefault(r["core"], []).append(r["cpu"])
    top = max((r["maxmhz"] for r in rows), default=0.0)
    p_cores = sorted({r["core"] for r in rows if r["maxmhz"] >= top * 0.95})
    e_cores = sorted({r["core"] for r in rows} - set(p_cores))
    if e_cores and p_cores:
        half = len(p_cores) // 2
        llm = [c for core in p_cores[half:] for c in by_core[core]]
        agents = [c for core in e_cores for c in by_core[core]]
    else:
        cores = sorted(by_core)
        third = max(1, len(cores) // 3)
        llm = [c for core in cores[third:2 * third] for c in by_core[core]]
        agents = [c for core in cores[2 * third:] for c in by_core[core]]
        if not agents:                                    # tiny machines: share
            agents = llm = [c for core in cores for c in by_core[core]]
    total = len(rows)
    return {
        "pool_cpus": _ranges(sorted(set(llm) | set(agents))),
        "llm_cpus": _ranges(llm),
        "agent_cpus": _ranges(agents),
        "pool_cpu_quota": f"{max(100, total * 50)}%",       # half of all CPU time
    }


def mem_total_gb() -> int:
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // (1024 * 1024)
    return 0


def vram_mb() -> int:
    """Total memory of the first NVIDIA GPU, 0 if none."""
    if not shutil.which("nvidia-smi"):
        return 0
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
        return int(out.split()[0])
    except Exception:  # noqa: BLE001
        return 0


def model_plan(vram: int) -> dict:
    """A model and slot count that fit the GPU (qwen3 sizes at 8k context)."""
    if vram >= 12000:
        return {"model": "qwen3:8b", "num_parallel": 2}     # ~9 GB: two slots
    if vram >= 8000:
        return {"model": "qwen3:8b", "num_parallel": 1}     # ~7 GB
    if vram >= 5000:
        return {"model": "qwen3:4b", "num_parallel": 2}
    return {"model": "qwen3:4b", "num_parallel": 1}          # CPU or a small GPU: slow


def plan() -> dict:
    p = cpu_plan(cpus())
    mem = mem_total_gb()
    p["pool_memory_max"] = f"{max(4, min(24, int(mem * 0.4)))}G"
    p["vram_mb"] = vram_mb()
    p.update(model_plan(p["vram_mb"]))
    p["cpu_count"] = os.cpu_count() or 0
    p["mem_gb"] = mem
    return p
