"""千机链运行看板：python server.py  →  http://127.0.0.1:8765"""
from __future__ import annotations

import ipaddress
import json
import logging
import mimetypes
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dashboard import chain_config, control, details, paths, state  # noqa: E402

PORT = 8765
ALLOWED_NETS = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "::1/128", "100.64.0.0/10")]

paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=paths.DATA_DIR / "server.log", level=logging.INFO, encoding="utf-8",
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("dashboard")


class Handler(BaseHTTPRequestHandler):
    server_version = "ChainDashboard/1.0"

    def log_message(self, fmt, *args):  # 不往控制台刷访问日志
        pass

    # ---------- 工具 ----------
    def _allowed(self) -> bool:
        try:
            ip = ipaddress.ip_address(self.client_address[0].split("%")[0])
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip in n for n in ALLOWED_NETS)

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200):
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, msg: str, code: int = 400):
        self._json({"error": msg}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    # ---------- 路由 ----------
    def do_GET(self):
        if not self._allowed():
            return self._send(403, b"forbidden", "text/plain")
        url = urlparse(self.path)
        p = url.path
        try:
            if p in ("/", "/index.html"):
                return self._send(200, (paths.STATIC_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
            if p == "/api/state":
                return self._json(state.build_state())
            if p == "/api/config":
                return self._json(chain_config.list_steps())
            if p.startswith("/api/day/"):
                return self._json(state.day_detail(p.rsplit("/", 1)[1]))
            if p.startswith("/api/step/"):
                _, _, _, run_id, idx = p.split("/")
                return self._json(state.step_detail(run_id, int(idx)))
            if p == "/api/file":
                f = unquote(parse_qs(url.query).get("path", [""])[0])
                if not details.is_allowed_file(f) or not Path(f).exists():
                    return self._error("不允许访问这个文件", 403)
                ctype = mimetypes.guess_type(f)[0] or "application/octet-stream"
                return self._send(200, Path(f).read_bytes(), ctype, {"Cache-Control": "max-age=86400"})
            return self._error("not found", 404)
        except KeyError as e:
            return self._error(str(e).strip("'"), 404)
        except Exception as e:
            log.error("GET %s failed\n%s", self.path, traceback.format_exc())
            return self._error(f"服务出错：{e}", 500)

    def do_POST(self):
        if not self._allowed():
            return self._send(403, b"forbidden", "text/plain")
        p = urlparse(self.path).path
        try:
            if p == "/api/run-all":
                return self._json({"message": control.run_all()})
            if p.startswith("/api/run-step/"):
                return self._json({"message": control.run_step(int(p.rsplit("/", 1)[1]))})
            if p == "/api/stop":
                return self._json({"message": control.stop()})
            if p == "/api/config":
                steps = chain_config.save_changes(self._body().get("steps", []))
                return self._json({"message": "已保存", "steps": steps})
            return self._error("not found", 404)
        except (RuntimeError, ValueError) as e:
            return self._error(str(e))
        except Exception as e:
            log.error("POST %s failed\n%s", self.path, traceback.format_exc())
            return self._error(f"服务出错：{e}", 500)


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("dashboard listening on %s (admin=%s)", PORT, control.is_admin())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
