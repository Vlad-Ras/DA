"""Real Nginx routing regression with a local synthetic A readiness endpoint.

Run with an installed nginx binary, without Docker, internet, or production data.
Only the listen address and A upstream address are replaced in the actual config.
"""

import http.client
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "nginx" / "gateway.conf"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Core(BaseHTTPRequestHandler):
    ready = True

    def do_GET(self):
        assert self.path == "/health"
        self.send_response(200 if self.ready else 503)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(
            b'{"status":"ok"}' if self.ready else
            b'{"code":"DB_UNAVAILABLE","message":"Database unavailable","requestId":"fixture"}'
        )

    def log_message(self, *_):
        pass


def request(port):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def main():
    source = CONFIG.read_text(encoding="utf-8")
    assert "location = /health {" in source
    assert "return 200 \"ok\";" not in source
    nginx = shutil.which("nginx")
    if not nginx:
        raise SystemExit("SKIP: nginx executable unavailable; run on an isolated Nginx test host")
    core = ThreadingHTTPServer(("127.0.0.1", 0), Core)
    thread = threading.Thread(target=core.serve_forever, daemon=True)
    thread.start()
    port = free_port()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        translated = source.replace("listen 8080;", f"listen 127.0.0.1:{port};").replace(
            "core-web:8080", f"127.0.0.1:{core.server_port}"
        )
        conf = root / "nginx.conf"
        conf.write_text(
            "daemon off; master_process off; error_log stderr;\n"
            f"pid {root / 'nginx.pid'};\n"
            "events {}\nhttp { access_log off;\n"
            + "".join(
                f"{kind}_temp_path {root / kind};\n"
                for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
            )
            + translated
            + "\n}\n",
            encoding="utf-8",
        )
        proc = subprocess.Popen(
            [nginx, "-p", tmp + "/", "-c", str(conf)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            for _ in range(50):
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read().decode())
                try:
                    first = request(port)
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Nginx did not start")
            assert first == (200, {"status": "ok"})
            # B and D are deliberately absent. A readiness remains independent.
            Core.ready = False
            status, body = request(port)
            assert status == 503 and body["code"] == "DB_UNAVAILABLE"
            core.shutdown()
            core.server_close()
            status, body = request(port)
            assert status == 503 and body["code"] == "MODULE_UNAVAILABLE"
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            if thread.is_alive():
                core.shutdown()
                core.server_close()
    print("PASS: actual gateway JSON readiness, A/DB failure, B/D absent")


if __name__ == "__main__":
    main()
