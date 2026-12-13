"""The AAH hub: a local web page for status, agents, settings, the guide, the inbox and logs.

    aah hub              serve on http://127.0.0.1:7480 (prints the link with its key)
    aah hub url          print the link

It listens on 127.0.0.1 only. Every /api call must carry the key (header
X-AAH-Key) from ~/.config/agents-at-home/hub-key, which the link passes to the
page after '#'. A custom header can't be sent cross-site without the hub's
consent (it gives none), so other web pages can't drive it.

The hub runs as you and changes things through the sah-agents command; changes
that need root (units, firewall) go through 'sah-agents apply', the narrow root
helper your polkit rule allows.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

PORT = int(os.environ.get("AAH_HUB_PORT", "7480"))
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "agents-at-home"
KEY_FILE = CONF_DIR / "hub-key"
PAGE = Path(__file__).with_name("index.html")
HUB_UNIT = "aah-hub.service"
GUIDE_FILES = ("morals.md", "user_guidelines.md", "defaults.md")
FILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
AGENT_NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
CONFIG_KEY = re.compile(r"^[a-z_][a-z0-9_]*(\.[A-Za-z0-9_-]+){0,3}$")
MAX_JSON = 1 << 20
MAX_UPLOAD = 512 << 20
_lock = threading.Lock()          # one change at a time


def key() -> str:
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    if not KEY_FILE.exists():
        fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    return KEY_FILE.read_text().strip()


def url() -> str:
    return f"http://127.0.0.1:{PORT}/#k={key()}"


# --- talking to sah-agents ---------------------------------------------------------------------
def sah_agents() -> str:
    found = os.environ.get("AAH_SAH_AGENTS") or shutil.which("sah-agents")
    if found:
        return found
    local = Path.home() / ".local/bin/sah-agents"
    if local.exists():
        return str(local)
    raise RuntimeError("sah-agents isn't installed (run the AAH installer)")


def sa(*args: str, stdin: str | None = None, env: dict | None = None,
       timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run([sah_agents(), *args], input=stdin, capture_output=True, text=True,
                          timeout=timeout, env={**os.environ, **(env or {})})


def sa_json(*args: str):
    r = sa(*args)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"sah-agents {' '.join(args)} failed")
    return json.loads(r.stdout)


def result(r: subprocess.CompletedProcess) -> dict:
    out = (r.stdout + r.stderr).strip()
    return {"ok": r.returncode == 0, "output": out}


# --- the API -------------------------------------------------------------------------------------
class Api:
    """Each method returns a JSON-able value or raises ValueError (400) / RuntimeError (500)."""

    def state(self) -> dict:
        cfg = sa_json("config", "show")
        inbox = Path(cfg["service"]["inbox"])
        return {
            "status": sa_json("status", "--json"),
            "agents": sa_json("list", "--json"),
            "packs": sa_json("packs"),
            "config": cfg,
            "config_path": sa("config", "path").stdout.strip(),
            "inbox": self.inbox_list(inbox),
            "inbox_dir": str(inbox),
        }

    @staticmethod
    def inbox_list(inbox: Path) -> list:
        if not inbox.is_dir():
            return []
        return [{"name": p.name, "size": p.stat().st_size}
                for p in sorted(inbox.iterdir()) if p.is_file()]

    def lifecycle(self, verb: str) -> dict:
        if verb not in ("up", "down", "apply"):
            raise ValueError("unknown action")
        # 'down' from the hub stops everything but the hub itself.
        env = {"SAH_AGENTS_KEEP": HUB_UNIT} if verb == "down" else None
        return result(sa(verb, env=env, timeout=300))

    def define_agent(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ValueError("expected a definition")
        enable = body.pop("enable", None)
        r = sa("agent", "define", stdin=json.dumps(body))
        if r.returncode == 0 and enable is not None:
            on = body.get("name", "") in sa_json("config", "get", "service.agents")
            if bool(enable) != on:
                r2 = sa("config", "add" if enable else "remove", "service.agents", body["name"])
                r = subprocess.CompletedProcess(r.args, r2.returncode, r.stdout + r2.stdout, r.stderr + r2.stderr)
        return result(r)

    def delete_agent(self, name: str) -> dict:
        self._agent(name)
        return result(sa("agent", "delete", name))

    def enable_agent(self, name: str, body: dict) -> dict:
        self._agent(name)
        return result(sa("config", "add" if body.get("on") else "remove", "service.agents", name))

    def set_profile(self, name: str, body: dict) -> dict:
        self._agent(name)
        k = str(body.get("key", ""))
        if not re.fullmatch(r"[a-z_]{1,40}", k):
            raise ValueError("bad profile key")
        return result(sa("config", "set", f"agents.{name}.{k}", self._value(body.get("value"))))

    def set_config(self, body: dict) -> dict:
        k = str(body.get("key", ""))
        if not CONFIG_KEY.match(k):
            raise ValueError("bad setting name")
        return result(sa("config", "set", k, self._value(body.get("value"))))

    def guide_get(self, name: str) -> dict:
        return {"name": name, "text": self._guide(name).read_text() if self._guide(name).exists() else ""}

    def guide_put(self, name: str, body: dict) -> dict:
        text = body.get("text")
        if not isinstance(text, str) or len(text) > 200_000:
            raise ValueError("expected text")
        p = self._guide(name)
        tmp = p.with_name(f".{p.name}.tmp")
        tmp.write_text(text)
        os.chmod(tmp, p.stat().st_mode & 0o777 if p.exists() else 0o640)
        tmp.replace(p)
        return {"ok": True, "output": f"Saved {p}. Agents read it on their next turn."}

    def inbox_delete(self, name: str) -> dict:
        p = self._inbox_path(name)
        if not p.is_file():
            raise ValueError("no such file")
        p.unlink()
        return {"ok": True, "output": f"Deleted {name}"}

    def logs(self, unit: str, n: int) -> dict:
        allowed = set(sa_json("status", "--json"))
        if unit != "all" and unit not in allowed:
            raise ValueError("unknown unit")
        args = ["journalctl", "--no-pager", "-o", "short", "-n", str(max(10, min(n, 2000)))]
        for u in (sorted(allowed) if unit == "all" else [unit]):
            args += ["-u", u]
        r = subprocess.run(args, capture_output=True, text=True, timeout=30)
        return {"ok": r.returncode == 0, "output": (r.stdout or r.stderr)}

    def check(self) -> dict:
        return result(sa("check", timeout=120))

    # --- helpers
    @staticmethod
    def _agent(name: str) -> None:
        if not AGENT_NAME.match(name):
            raise ValueError("bad agent name")

    @staticmethod
    def _value(v) -> str:
        """sah-agents config set takes text: lists as 'a, b', booleans as true/false."""
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, list):
            return ", ".join(str(i) for i in v)
        if v is None or isinstance(v, dict):
            raise ValueError("expected a value")
        return str(v)

    @staticmethod
    def _guide(name: str) -> Path:
        if name not in GUIDE_FILES:
            raise ValueError("unknown guide file")
        return Path(sa("guide", "path").stdout.strip()) / name

    def _inbox_path(self, name: str) -> Path:
        if not FILE_NAME.match(name):
            raise ValueError("file names: letters, digits, '.', '_' and '-'")
        return Path(sa_json("config", "get", "service.inbox")) / name


# --- HTTP ------------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "aah-hub"
    api = Api()
    hub_key = ""
    port = PORT

    def log_message(self, fmt, *args):         # quiet: the journal gets errors only
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value) -> None:
        self._send(status, json.dumps(value).encode(), "application/json")

    def _host_ok(self) -> bool:
        # Refuse other host names (DNS rebinding).
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def _authorized(self) -> bool:
        return hmac.compare_digest(self.headers.get("X-AAH-Key", ""), self.hub_key)

    def _body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_JSON:
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw or b"{}")

    def _route(self, method: str) -> None:
        if not self._host_ok():
            return self._send(HTTPStatus.MISDIRECTED_REQUEST, b"wrong host", "text/plain")
        u = urlparse(self.path)
        parts = [unquote(p) for p in u.path.strip("/").split("/") if p]
        if method == "GET" and not parts:
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if not parts or parts[0] != "api":
            return self._send(404, b"not found", "text/plain")
        if not self._authorized():
            return self._json(401, {"error": "missing or wrong hub key: open the link from 'aah hub url'"})
        try:
            value = self._dispatch(method, parts[1:], parse_qs(u.query))
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        except (RuntimeError, subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as exc:
            return self._json(500, {"error": str(exc).strip()})
        self._json(200, value)

    def _dispatch(self, method: str, p: list[str], q: dict):
        a = self.api
        route = (method, *p[:1])
        if route == ("GET", "state"):
            return a.state()
        if route == ("GET", "check"):
            return a.check()
        if route == ("GET", "logs"):
            return a.logs(q.get("unit", ["all"])[0], int(q.get("n", ["200"])[0]))
        if method == "GET" and p[:1] == ["guide"] and len(p) == 2:
            return a.guide_get(p[1])
        with _lock:                                  # changes: one at a time
            if method == "POST" and len(p) == 1 and p[0] in ("up", "down", "apply"):
                return a.lifecycle(p[0])
            if route == ("POST", "agents") and len(p) == 1:
                return a.define_agent(self._body_json())
            if p[:1] == ["agents"] and len(p) == 2 and method == "DELETE":
                return a.delete_agent(p[1])
            if p[:1] == ["agents"] and len(p) == 3 and method == "POST":
                if p[2] == "enabled":
                    return a.enable_agent(p[1], self._body_json())
                if p[2] == "profile":
                    return a.set_profile(p[1], self._body_json())
            if route == ("POST", "config"):
                return a.set_config(self._body_json())
            if method == "PUT" and p[:1] == ["guide"] and len(p) == 2:
                return a.guide_put(p[1], self._body_json())
            if method == "PUT" and p[:1] == ["inbox"] and len(p) == 2:
                return self._upload(p[1])
            if method == "DELETE" and p[:1] == ["inbox"] and len(p) == 2:
                return a.inbox_delete(p[1])
        raise ValueError(f"no such call: {method} /api/{'/'.join(p)}")

    def _upload(self, name: str) -> dict:
        target = self.api._inbox_path(name)
        if not target.parent.is_dir():
            raise RuntimeError(f"the inbox {target.parent} doesn't exist (run sah-agents' install.sh --service)")
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_UPLOAD:
            raise ValueError("file too large")
        tmp = target.with_name(f".{target.name}.part")
        with open(tmp, "wb") as f:
            left = n
            while left:
                chunk = self.rfile.read(min(left, 1 << 16))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            tmp.unlink(missing_ok=True)
            raise ValueError("upload cut short")
        os.chmod(tmp, 0o640)
        tmp.replace(target)
        return {"ok": True, "output": f"Saved {target.name} ({n} bytes) to the inbox"}

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")


def make_server(port: int = PORT, api: Api | None = None) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"hub_key": key(), "port": port,
                                                "api": api or Api()})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def serve(port: int = PORT) -> int:
    srv = make_server(port)
    print(f"AAH hub: {url()}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["url"]:
        print(url())
        return 0
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return serve()
