#!/usr/bin/env python3
"""WARP 分流网关的服务控制。仅由生命周期脚本和已鉴权管理页调用。"""
import argparse
import hashlib
import ipaddress
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
ETC = Path(os.environ.get("WARP_GW_ETC", APP / "etc"))
VAR = Path(os.environ.get("WARP_GW_VAR", APP / "var"))
SETTINGS = ETC / "settings.json"
DEFAULTS = APP / "server" / "settings.json"
UNIT_DIR = Path("/etc/systemd/system")
PRIVOXY_CONFIG = Path("/etc/privoxy/warp-gateway.conf")
WEB_UNIT = "warp-gateway-web.service"
SOCKS_UNIT = "warp-gateway-socks.service"
HTTP_UNIT = "warp-gateway-privoxy.service"
PAC_UNIT = "warp-gateway-pac.service"
UNITS = [WEB_UNIT, SOCKS_UNIT, HTTP_UNIT, PAC_UNIT]
LEGACY = ["warp-autoconnect.service", "warp-socks.service", "pac.service"]
BUNDLED_CLIENT = APP / "vendor" / "cloudflare-mesh_amd64.deb"
BUNDLED_SHA256 = APP / "vendor" / "cloudflare-mesh_amd64.deb.sha256"
SETUP_MARKER = ETC / "warp-initialized"

# 安装时备份、卸载时要还原回去的系统文件（备份名 -> 目标路径）
_RESTORE_TARGETS = [
    ("config", Path("/etc/privoxy/config")),
    ("github.pac", Path("/var/www/pac/github.pac")),
]


def _apt(action, *packages):
    """调用 apt-get 且不让失败中断卸载；返回值写入卸载日志便于排查。"""
    try:
        result = subprocess.run(
            ["apt-get", action, "-y", *packages],
            capture_output=True, text=True, timeout=600,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print("apt-get %s %s 失败：%s" % (action, " ".join(packages), exc))
        return False
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip().splitlines()[-3:]
        print("apt-get %s %s 未成功：%s" % (action, " ".join(packages), " / ".join(tail)))
        return False
    return True


def client_sha256():
    """校验值由构建脚本从 Cloudflare 官方源取得，源码里不写死客户端版本。"""
    if not BUNDLED_SHA256.is_file():
        raise RuntimeError("安装包缺少 vendor/cloudflare-mesh_amd64.deb.sha256")
    value = BUNDLED_SHA256.read_text(encoding="utf-8").split()[0].strip().lower()
    if len(value) != 64:
        raise RuntimeError("客户端校验文件格式不正确")
    return value



def run(args, timeout=30, check=False):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if check:
            raise RuntimeError(str(exc))
        return 1, "", str(exc)
    if check and result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip())
    return result.returncode, result.stdout, result.stderr


def systemctl(*args, check=False):
    return run(["systemctl", *args], timeout=90, check=check)


def load():
    with DEFAULTS.open(encoding="utf-8") as f:
        data = json.load(f)
    if SETTINGS.exists():
        with SETTINGS.open(encoding="utf-8") as f:
            data.update(json.load(f))
    return data


def port_available(port):
    for family, address in [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")]:
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.bind((address, port))
        except OSError:
            if family == socket.AF_INET:
                return False
    return True


def wait_port(port, timeout=12):
    for _ in range(timeout * 2):
        if not port_available(port):
            return True
        time.sleep(0.5)
    return False


def setup_warp():
    """已有注册保持原样；只有缺少客户端时才安装内置官方包。"""
    if platform.machine() != "x86_64":
        raise RuntimeError("自包含安装仅支持 x86_64 飞牛 NAS")
    if not shutil.which("warp-cli") or not Path("/bin/warp-svc").is_file():
        if not BUNDLED_CLIENT.is_file():
            raise RuntimeError("安装包缺少内置 Cloudflare WARP 客户端")
        if hashlib.sha256(BUNDLED_CLIENT.read_bytes()).hexdigest() != client_sha256():
            raise RuntimeError("内置 WARP 客户端校验失败，拒绝安装")
        subprocess.run(["apt-get", "update"], check=True)
        subprocess.run(["apt-get", "install", "-y", str(BUNDLED_CLIENT)], check=True)
        VAR.mkdir(parents=True, exist_ok=True)
        (VAR / "client-installed-by-app").write_text("cloudflare-mesh\n")
    missing = [name for name in ("socat", "privoxy") if not shutil.which(name)]
    if missing:
        subprocess.run(["apt-get", "update"], check=True)
        subprocess.run(["apt-get", "install", "-y", *missing], check=True)
        VAR.mkdir(parents=True, exist_ok=True)
        (VAR / "dependencies-installed-by-app").write_text("\n".join(missing) + "\n")
    if not package_installed("cloudflare-warp") and not package_installed("cloudflare-mesh"):
        raise RuntimeError("WARP 客户端安装后未正确登记，请检查安装日志")
    systemctl("enable", "--now", "warp-svc", check=True)
    if not run(["warp-cli", "--accept-tos", "status"], timeout=20)[0] == 0:
        raise RuntimeError("WARP 守护进程未启动")
    if not (Path("/var/lib/cloudflare-warp") / "reg.json").is_file():
        run(["warp-cli", "--accept-tos", "registration", "new"], timeout=60, check=True)
    run(["warp-cli", "--accept-tos", "mode", "proxy"], timeout=30, check=True)
    run(["warp-cli", "--accept-tos", "proxy", "port", str(load()["socks_port"] - 1)], timeout=30, check=True)
    run(["warp-cli", "--accept-tos", "tunnel", "protocol", "set", "MASQUE"], timeout=30, check=True)
    SETUP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    SETUP_MARKER.write_text("已检测客户端与注册；已配置 proxy、端口和 MASQUE\n")


def package_installed(name):
    r = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status}", name], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "installed"


_WARP_STATUS_ZH = {
    "connected": "已连接",
    "connecting": "正在连接",
    "disconnected": "未连接",
    "unable to connect": "无法连接",
    "no network": "无网络",
    "unknown": "未知",
}

_WARP_NETWORK_ZH = {"healthy": "网络正常", "unhealthy": "网络异常"}


def zh_warp(text):
    """把 warp-cli status 的英文输出翻成中文，认不出的行原样保留。"""
    parts = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        key, sep, value = line.partition(":")
        if not sep:
            parts.append(line)
            continue
        label = key.strip().lower()
        value = value.strip()
        if label in ("status update", "status"):
            parts.append("状态：" + _WARP_STATUS_ZH.get(value.lower(), value))
        elif label == "network":
            parts.append("网络：" + _WARP_NETWORK_ZH.get(value.lower(), value))
        elif label == "time since last handshake":
            parts.append("最近握手：" + value + " 前")
        else:
            parts.append(key.strip() + "：" + value)
    return " · ".join(parts) if parts else text


def warp_meta():
    """隧道诊断信息：协议、接入点、延迟、丢包、最近握手。取不到就返回空串。"""
    try:
        out = subprocess.run(["warp-cli", "--accept-tos", "tunnel", "stats"],
                             capture_output=True, text=True, timeout=6).stdout
    except Exception:
        return ""

    parts = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("Tunnel Protocol:"):
            parts.append("协议 " + line.split(":", 1)[1].strip())
        elif line.startswith("Endpoints:"):
            ep = line.split(":", 1)[1].strip().split(",")[0].strip()
            if ep:
                parts.append("接入点 " + ep)
        elif line.startswith("Estimated latency:"):
            parts.append("延迟 " + line.split(":", 1)[1].strip())
        elif line.startswith("Estimated loss:"):
            parts.append("丢包 " + line.split(":", 1)[1].strip())
        elif line.startswith("Time since last handshake:"):
            parts.append("最近握手 " + line.split(":", 1)[1].strip() + " 前")
    return " · ".join(parts)


def warp_status():
    rc, out, err = run(["warp-cli", "--accept-tos", "status"], timeout=15)
    text = (out + err).strip()
    if rc != 0 and "Terms of Service" in text:
        run(["warp-cli", "--accept-tos", "connect"], timeout=45)
        rc, out, err = run(["warp-cli", "--accept-tos", "status"], timeout=15)
        text = (out + err).strip()
    if "Terms of Service" in text:
        return {"installed": bool(shutil.which("warp-cli")), "connected": False, "detail": zh_warp(text)}
    connected = rc == 0 and "Connected" in text and "Disconnected" not in text
    detail = zh_warp(text)
    if connected:
        meta = warp_meta()
        if meta:
            detail += " · " + meta
    return {
        "installed": bool(shutil.which("warp-cli")),
        "connected": connected,
        "detail": detail,
    }


def local_ip():
    rc, out, _ = run(["hostname", "-I"])
    for value in out.split():
        try:
            address = ipaddress.ip_address(value)
            if address.version == 4 and not address.is_loopback:
                return value
        except ValueError:
            pass
    return "127.0.0.1"


def pac_content(data, host):
    rules = "\n".join(
        f'  if (host == "{domain}" || dnsDomainIs(host, ".{domain}")) return proxy;'
        for domain in data["domains"]
    )
    return f'''function FindProxyForURL(url, host) {{
  var proxy = "PROXY {host}:{data['http_port']}";
{rules}
  return "DIRECT";
}}
'''


def install_units(data):
    host = data["listen_address"] or local_ip()
    common = {
        "host": host,
        "etc": ETC,
        "var": VAR,
        "app": APP,
        "python": sys.executable,
        "port": int(os.environ.get("TRIM_SERVICE_PORT", "18080")),
        "SOCKS_UNIT": SOCKS_UNIT,
        "HTTP_UNIT": HTTP_UNIT,
        "PAC_UNIT": PAC_UNIT,
        "socks": data["socks_port"],
        "http": data["http_port"],
        "pac": data["pac_port"],
    }
    web = '''[Unit]
Description=WARP Gateway Management
After=network-online.target warp-svc.service
Wants=network-online.target
Before={SOCKS_UNIT} {HTTP_UNIT} {PAC_UNIT}
Wants={SOCKS_UNIT}
Requires={SOCKS_UNIT}
ConditionPathExists={etc}/auth.json

[Service]
Environment=PYTHONUTF8=1
Type=simple
ExecStart={python} {app}/server/web.py
Environment=WARP_GW_ETC={etc}
Environment=WARP_GW_VAR={var}
Environment=WARP_GW_WEB_PORT={port}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
'''.format(**common)
    socks = '''[Unit]
Description=WARP Gateway LAN SOCKS5
After=network-online.target warp-svc.service
Wants=network-online.target

[Service]
Environment=PYTHONUTF8=1
Type=simple
ExecStart=/usr/bin/socat TCP-LISTEN:{socks},bind={host},fork,reuseaddr TCP:127.0.0.1:40000
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
'''.format(**common)
    privoxy = PRIVOXY_CONFIG
    rules = "\n".join(f"forward-socks5t .{domain}/ 127.0.0.1:40000 ." for domain in data["domains"])
    privoxy.write_text(
        "confdir /etc/privoxy\n"
        "toggle 1\n"
        "enable-remote-toggle 0\n"
        "enable-edit-actions 0\n"
        "accept-intercepted-requests 0\n"
        "allow-cgi-request-crunching 0\n"
        f"listen-address {host}:{data['http_port']}\n"
        + rules + "\n", encoding="utf-8"
    )
    os.chmod(privoxy, 0o644)
    http = '''[Unit]
Description=WARP Gateway Privoxy
After=network-online.target warp-svc.service
Wants=network-online.target

[Service]
Environment=PYTHONUTF8=1
Type=simple
ExecStart=/usr/sbin/privoxy --no-daemon --user privoxy /etc/privoxy/warp-gateway.conf
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
'''.format(**common)
    pac = '''[Unit]
Description=WARP Gateway PAC
After=network-online.target
Wants=network-online.target

[Service]
Environment=PYTHONUTF8=1
Type=simple
ExecStart={python} {app}/server/pac_server.py
Environment=WARP_GW_ETC={etc}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
'''.format(**common)
    for name, text in [(WEB_UNIT, web), (SOCKS_UNIT, socks), (HTTP_UNIT, http), (PAC_UNIT, pac)]:
        (UNIT_DIR / name).write_text(text, encoding="utf-8")
    systemctl("daemon-reload", check=True)


def stop_legacy():
    for unit in LEGACY + ["privoxy.service"]:
        systemctl("disable", "--now", unit)


def command_install(_):
    ETC.mkdir(parents=True, exist_ok=True)
    VAR.mkdir(parents=True, exist_ok=True)
    backup = ETC / "迁移前备份"
    backup.mkdir(exist_ok=True)
    for name in LEGACY + ["privoxy.service", "warp-svc.service"]:
        source = Path("/etc/systemd/system") / name
        if not source.exists():
            source = Path("/lib/systemd/system") / name
        if source.exists() and not (backup / name).exists():
            shutil.copy2(source, backup / name)
    for source in [Path("/var/www/pac/github.pac"), Path("/etc/privoxy/config")]:
        if source.exists() and not (backup / source.name).exists():
            shutil.copy2(source, backup / source.name)
    if not shutil.which("warp-cli"):
        setup_warp()
    elif not shutil.which("socat") or not shutil.which("privoxy"):
        setup_warp()
    if not SETTINGS.exists():
        shutil.copy2(DEFAULTS, SETTINGS)
    os.chmod(SETTINGS, 0o600)
    install_units(load())
    print("已备份原代理服务。已有 WARP 注册保持不变；应用启动时接管局域网代理。")


def command_start(_):
    data = load()
    active_keys = ["socks_port"]
    if data["http_enabled"] or data["pac_enabled"]:
        active_keys.append("http_port")
    if data["pac_enabled"]:
        active_keys.append("pac_port")
    web_port = int(os.environ.get("TRIM_SERVICE_PORT", "18080"))
    if systemctl("is-active", "--quiet", WEB_UNIT)[0] != 0:
        for key in active_keys:
            if not port_available(data[key]):
                raise RuntimeError(f"端口 {data[key]} 已被占用，请先修改设置或停用旧代理服务。")
    if not port_available(web_port) and systemctl("is-active", "--quiet", WEB_UNIT)[0] != 0:
        raise RuntimeError(f"管理页端口 {web_port} 已被占用。")
    for key in active_keys:
        if data[key] == web_port:
            raise RuntimeError(f"代理端口不能与管理页端口 {web_port} 相同。")
    for unit in LEGACY + ["privoxy.service"]:
        if systemctl("is-active", "--quiet", unit)[0] == 0:
            stop_legacy()
            break
    install_units(data)
    setup_warp()
    for unit, enabled in [(SOCKS_UNIT, True), (HTTP_UNIT, data["http_enabled"]), (PAC_UNIT, data["pac_enabled"])]:
        if enabled:
            systemctl("enable", "--now", unit, check=True)
        else:
            systemctl("disable", "--now", unit)
    if data.get("auto_connect", True) and not warp_status()["connected"]:
        run(["warp-cli", "--accept-tos", "connect"], timeout=45)
    systemctl("enable", "--now", WEB_UNIT, check=True)
    web_port = int(os.environ.get("TRIM_SERVICE_PORT", "18080"))
    if not wait_port(web_port):
        raise RuntimeError("管理端启动失败，请查看应用日志。")
    print(f"管理页已启动，端口 {web_port}。")


def command_stop(_):
    systemctl("disable", "--now", *UNITS)
    (VAR / "web.pid").unlink(missing_ok=True)
    print("已停止局域网代理和管理页；Cloudflare WARP 本体保持原状态。")


def command_status(_):
    if systemctl("is-active", "--quiet", WEB_UNIT)[0] == 0:
        print("running")
        return 0
    return 3


def command_apply(_):
    data = load()
    install_units(data)
    setup_warp()
    for unit, enabled in [(SOCKS_UNIT, True), (HTTP_UNIT, data["http_enabled"]), (PAC_UNIT, data["pac_enabled"])]:
        if enabled:
            systemctl("enable", unit, check=True)
            if systemctl("is-active", "--quiet", unit)[0] == 0:
                systemctl("restart", unit, check=True)
            else:
                systemctl("start", unit, check=True)
        else:
            systemctl("disable", "--now", unit)
    if data.get("auto_connect", True) and not warp_status()["connected"]:
        run(["warp-cli", "--accept-tos", "connect"], timeout=45)
    print("设置已应用，SOCKS5、Privoxy 和 PAC 已重新加载。")


def command_uninstall(_):
    """彻底卸载：把系统改回安装前的样子。

    顺序很重要：先停服务、清私有配置，再还原安装时备份的系统文件，
    最后才卸掉本套件自己安装的客户端与依赖，避免依赖被提前移除导致清理失败。
    """
    # 1. 停用并删除本套件的 systemd 单元
    systemctl("disable", "--now", *UNITS)
    (VAR / "web.pid").unlink(missing_ok=True)
    for unit in UNITS:
        (UNIT_DIR / unit).unlink(missing_ok=True)

    # 2. 删除本套件生成的 privoxy 配置
    PRIVOXY_CONFIG.unlink(missing_ok=True)

    # 3. 还原安装时备份过的系统文件：原有代理单元、privoxy 主配置、旧 PAC 文件
    backup = ETC / "迁移前备份"
    restored_units = []
    restored_files = []
    for name in LEGACY + ["privoxy.service"]:
        source = backup / name
        if source.exists():
            shutil.copy2(source, UNIT_DIR / name)
            restored_units.append(name)
    for name, target in _RESTORE_TARGETS:
        source = backup / name
        if source.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            restored_files.append(str(target))
    systemctl("daemon-reload")
    for name in restored_units:
        systemctl("enable", "--now", name)

    # 4. 卸掉本套件安装的 WARP 客户端（会连带删除其免费注册，回到安装前）
    if (VAR / "client-installed-by-app").exists():
        for package in ("cloudflare-warp", "cloudflare-mesh"):
            if package_installed(package):
                _apt("remove", package)
        (VAR / "client-installed-by-app").unlink(missing_ok=True)

    # 5. 卸掉本套件补装的依赖（安装前本来就有就不会被记录）
    deps = VAR / "dependencies-installed-by-app"
    if deps.exists():
        names = deps.read_text(encoding="utf-8").split()
        if names:
            _apt("remove", *names)
        deps.unlink(missing_ok=True)

    # 6. 清掉本套件写在配置/数据目录里的文件
    for name in ("auth.json", "settings.json", "privoxy.conf", "privoxy.base.conf", "warp-initialized"):
        (ETC / name).unlink(missing_ok=True)
    shutil.rmtree(backup, ignore_errors=True)

    detail = "已恢复安装前的系统状态"
    if restored_units:
        detail += "；已重新启用原有服务：" + "、".join(restored_units)
    if restored_files:
        detail += "；已还原文件：" + "、".join(restored_files)
    print(detail + "。")


def command_status_json(_):
    data = load()
    warp = warp_status()
    host = data["listen_address"] or local_ip()
    active = lambda unit: systemctl("is-active", "--quiet", unit)[0] == 0
    result = {
        "settings": data,
        "host": host,
        "web_active": active(WEB_UNIT),
        "socks_active": active(SOCKS_UNIT),
        "http_active": active(HTTP_UNIT),
        "pac_active": active(PAC_UNIT),
        "warp": warp,
        "pac_url": f"http://{host}:{data['pac_port']}/github.pac" if data["pac_enabled"] else "",
        "missing": [name for name in ["warp-cli", "socat"] if not shutil.which(name)],
    }
    print(json.dumps(result, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["install", "start", "stop", "status", "apply", "uninstall", "status-json"])
    args = parser.parse_args()
    try:
        code = globals()["command_" + args.command.replace("-", "_")](args)
        return code or 0
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
