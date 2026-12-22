#!/usr/bin/env python3
"""仅使用 Python 标准库的局域网管理端。"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from control import local_ip

APP = Path(__file__).resolve().parent.parent
ETC = Path(os.environ["WARP_GW_ETC"])
VAR = Path(os.environ["WARP_GW_VAR"])
WEB = APP / "web"
PORT = int(os.environ.get("WARP_GW_WEB_PORT", "18080"))
LOCK = threading.Lock()
SESSIONS = {}
LOG = []


def log(message):
    with LOCK:
        LOG.append(time.strftime("%H:%M:%S ") + str(message)[:800])
        del LOG[:-30]


def run_control(command, timeout=110):
    result = subprocess.run(
        [sys.executable, str(APP / "server" / "control.py"), command],
        capture_output=True, text=True, timeout=timeout,
        env={**os.environ, "WARP_GW_ETC": str(ETC), "WARP_GW_VAR": str(VAR)},
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip())
    return result.stdout.strip()


def password_hash(password):
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        raise ValueError("密码长度须为 10–128 个字符")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000)
    return {"salt": salt.hex(), "hash": digest.hex(), "iterations": 310000}


def set_password(password):
    temporary = ETC / "auth.tmp"
    temporary.write_text(json.dumps(password_hash(password)), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(ETC / "auth.json")
    os.chmod(ETC / "auth.json", 0o600)


def check_password(password):
    try:
        data = json.loads((ETC / "auth.json").read_text(encoding="utf-8"))
        expected = bytes.fromhex(data["hash"])
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(data["salt"]), int(data["iterations"])
        )
        return hmac.compare_digest(actual, expected)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def normalize_domain(value):
    value = value.strip().lower().rstrip(".")
    labels = value.split(".")
    if len(labels) < 2 or len(value) > 253 or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in labels
    ):
        raise ValueError("域名格式不正确：" + value)
    return value


def public_status():
    data = json.loads(run_control("status-json"))
    data["settings"].pop("enabled", None)
    data["authenticated"] = not (ETC / "auth.json").exists()
    with LOCK:
        data["events"] = LOG[-12:]
    return data


def proxy_test(kind):
    if kind == "direct":
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request("https://github.com/", headers={"User-Agent": "WARP-Gateway-Test"})
        started = time.monotonic()
        try:
            with opener.open(request, timeout=25) as response:
                return {"ok": 200 <= response.status < 400, "detail": f"HTTP {response.status}，{time.monotonic()-started:.1f} 秒"}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)[:250]}

    settings = json.loads((ETC / "settings.json").read_text(encoding="utf-8"))
    if kind == "socks":
        port = settings["socks_port"]
    elif kind == "http":
        if not settings["http_enabled"]:
            raise ValueError("HTTP 代理已关闭")
        port = settings["http_port"]
    else:
        raise ValueError("未知测试类型")
    # 代理只监听在局域网地址上（listen_address 或本机第一个 IPv4），
    # 测试必须连同一个地址，否则 127.0.0.1 会被直接拒绝、误报失败。
    host = settings.get("listen_address") or local_ip()
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    endpoint = f"{host}:{port}"
    command = [
        "curl", "--silent", "--show-error", "--output", "/dev/null",
        "--max-time", "30", "--write-out", "HTTP %{http_code}，%{time_total} 秒",
        "--proxy", f"socks5h://{endpoint}" if kind == "socks" else f"http://{endpoint}",
        "https://github.com/",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=35)
    return {"ok": result.returncode == 0, "detail": (result.stdout or result.stderr).strip()[:300]}


class Handler(BaseHTTPRequestHandler):
    server_version = "WARP-Gateway"
    protocol_version = "HTTP/1.1"

    def session(self):
        header = self.headers.get("Cookie", "")
        jar = cookies.SimpleCookie()
        try:
            jar.load(header)
            token = jar["warp_gateway_session"].value
            item = SESSIONS.get(token)
            if item and item[0] > time.time() and secrets.compare_digest(item[1], self.client_address[0]):
                return token
        except (KeyError, cookies.CookieError):
            pass
        return None

    def require_auth(self):
        if self.session():
            return True
        self.send_json({"error": "请先登录"}, 401)
        return False

    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 32768:
                raise ValueError("请求内容为空或过大")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("请求格式不正确")
            return data
        except (ValueError, json.JSONDecodeError) as exc:
            raise ValueError("请求格式不正确") from exc

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/health":
            self.send_json({"ok": True, "initialized": (ETC / "auth.json").exists()})
            return
        if path.startswith("/api/"):
            if not self.require_auth():
                return
            if path == "/api/status":
                try:
                    self.send_json(public_status())
                except Exception as exc:
                    self.send_json({"error": str(exc)}, 500)
            else:
                self.send_json({"error": "接口不存在"}, 404)
            return
        if path not in ["/", "/index.html"]:
            self.send_error(404)
            return
        body = (WEB / "index.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            if path in ["/api/login", "/api/setup"]:
                if not hmac.compare_digest(self.headers.get("X-Requested-With", ""), "fetch"):
                    raise ValueError("请求校验失败")
                data = self.read_json()
                if path == "/api/setup" and (ETC / "auth.json").exists():
                    raise ValueError("管理密码已设置，请直接登录")
                if path == "/api/login" and not check_password(str(data.get("password", ""))):
                    time.sleep(0.6)
                    self.send_json({"error": "密码不正确"}, 401)
                    return
                if path == "/api/setup":
                    set_password(str(data.get("password", "")))
                token = secrets.token_urlsafe(32)
                SESSIONS[token] = (time.time() + 43200, self.client_address[0])
                for key in list(SESSIONS):
                    if SESSIONS[key][0] < time.time():
                        SESSIONS.pop(key, None)
                body = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Set-Cookie", f"warp_gateway_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200")
                self.end_headers()
                self.wfile.write(body)
                return
            if not self.require_auth():
                return
            if not hmac.compare_digest(self.headers.get("X-Requested-With", ""), "fetch"):
                raise ValueError("请求校验失败")
            data = self.read_json()
            if path == "/api/logout":
                SESSIONS.pop(self.session(), None)
                self.send_json({"ok": True})
            elif path == "/api/warp":
                action = data.get("action")
                if action not in ["connect", "disconnect", "reconnect"]:
                    raise ValueError("不支持的 WARP 操作")
                if action == "reconnect":
                    subprocess.run(["warp-cli", "--accept-tos", "disconnect"], capture_output=True, timeout=30)
                    action = "connect"
                result = subprocess.run(["warp-cli", "--accept-tos", action], capture_output=True, text=True, timeout=55)
                if result.returncode:
                    raise RuntimeError((result.stderr or result.stdout).strip())
                log("WARP " + {"connect": "连接", "disconnect": "断开"}[action])
                self.send_json({"ok": True, "detail": (result.stdout or "操作完成").strip()})
            elif path == "/api/test":
                self.send_json(proxy_test(data.get("type", "socks")))
            elif path == "/api/password":
                set_password(str(data.get("password", "")))
                SESSIONS.clear()
                self.send_json({"ok": True})
            elif path == "/api/settings":
                settings = json.loads((ETC / "settings.json").read_text(encoding="utf-8"))
                ports = {}
                for key in ["socks_port", "http_port", "pac_port"]:
                    value = data.get(key)
                    if isinstance(value, bool) or not isinstance(value, int) or not 1024 <= value <= 65535:
                        raise ValueError("端口须为 1024–65535 的整数")
                    ports[key] = value
                if len(set(ports.values())) != 3:
                    raise ValueError("SOCKS5、HTTP 和 PAC 端口不能相同")
                if PORT in ports.values():
                    raise ValueError(f"代理端口不能占用管理页端口 {PORT}")
                address = str(data.get("listen_address", "")).strip()
                if address:
                    ip = ipaddress.ip_address(address)
                    if ip.version != 4 or ip.is_unspecified or ip.is_multicast:
                        raise ValueError("监听地址须为本机有效的 IPv4 地址")
                    addresses = subprocess.run(["ip", "-4", "-json", "addr"], capture_output=True, text=True, timeout=10)
                    local_addresses = [entry["local"] for item in json.loads(addresses.stdout) for entry in item.get("addr_info", [])]
                    if address not in local_addresses:
                        raise ValueError("监听地址不是本机网卡地址")
                domains = [normalize_domain(str(item)) for item in data.get("domains", [])]
                if not 1 <= len(domains) <= 50 or len(set(domains)) != len(domains):
                    raise ValueError("请填写 1–50 个不重复的域名")
                settings.update(ports)
                previous = ETC / "settings.before-apply.json"
                shutil.copy2(ETC / "settings.json", previous)
                settings.update({
                    "listen_address": address,
                    "http_enabled": bool(data.get("http_enabled")),
                    "pac_enabled": bool(data.get("pac_enabled")),
                    "auto_connect": bool(data.get("auto_connect")),
                    "domains": domains,
                })
                temporary = ETC / "settings.tmp"
                temporary.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                temporary.replace(ETC / "settings.json")
                os.chmod(ETC / "settings.json", 0o600)
                try:
                    detail = run_control("apply")
                except Exception:
                    previous.replace(ETC / "settings.json")
                    run_control("apply")
                    raise
                previous.unlink(missing_ok=True)
                log("代理设置已保存并应用")
                self.send_json({"ok": True, "detail": detail})
            else:
                self.send_json({"error": "接口不存在"}, 404)
        except Exception as exc:
            log(str(exc))
            self.send_json({"error": str(exc)}, 400)

    def log_message(self, fmt, *args):
        print(self.client_address[0], fmt % args, flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "set-password":
        set_password(sys.stdin.readline().rstrip("\r\n"))
        sys.exit(0)
    ETC.mkdir(parents=True, exist_ok=True)
    VAR.mkdir(parents=True, exist_ok=True)
    for protected in [ETC / "auth.json", ETC / "settings.json"]:
        if protected.exists():
            os.chmod(protected, 0o600)
    if not (ETC / "auth.json").exists():
        log("管理密码尚未初始化，请通过安装向导设置。")
    (VAR / "web.pid").write_text(str(os.getpid()), encoding="ascii")
    log(f"管理端启动，监听 {PORT}")
    try:
        ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
    finally:
        (VAR / "web.pid").unlink(missing_ok=True)
