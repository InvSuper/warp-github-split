#!/usr/bin/env python3
"""单独的 PAC 端口保持与旧部署及浏览器配置兼容。"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from control import local_ip, pac_content

ETC = Path(os.environ["WARP_GW_ETC"])


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] not in ["/", "/github.pac"]:
            self.send_error(404)
            return
        data = json.loads((ETC / "settings.json").read_text(encoding="utf-8"))
        body = pac_content(data, data["listen_address"] or local_ip()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ns-proxy-autoconfig")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    data = json.loads((ETC / "settings.json").read_text(encoding="utf-8"))
    ThreadingHTTPServer((data["listen_address"] or local_ip(), data["pac_port"]), Handler).serve_forever()
