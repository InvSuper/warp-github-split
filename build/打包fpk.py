#!/usr/bin/env python3
"""把 fnos-app/ 目录打成飞牛 fnOS 可安装的 .fpk。

不依赖飞牛官方的 fnpack：fpk 本身就是 tar.gz，内部结构固定为
manifest + ICON.PNG + ICON_256.PNG + LICENSE + app.tgz + cmd/ + config/ + wizard/，
manifest 里的 checksum 是 app.tgz 的 MD5。
"""
import hashlib
import io
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "fnos-app"
DIST = ROOT / "产物"
FIXED_MTIME = 1766000000
PAD_WIDTH = 27


def read_manifest():
    values = {}
    for line in (SOURCE / "manifest").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def iter_app_files():
    """app.tgz 内的路径相对 app 目录；config/ 会同样平铺进 app.tgz，与官方打包保持一致。"""
    for path in sorted(SOURCE.joinpath("app").rglob("*")):
        if "__pycache__" in path.parts or path.suffix == ".pyc" or path.name.startswith("."):
            continue
        yield path.relative_to(SOURCE / "app"), path
    for path in sorted(SOURCE.joinpath("config").rglob("*")):
        yield path.relative_to(SOURCE), path


def build_app_tgz():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", compresslevel=9) as tar:
        for name, path in iter_app_files():
            if path.is_dir():
                info = tarfile.TarInfo(name.as_posix())
                info.type = tarfile.DIRTYPE
                info.mode = 0o700
                info.mtime = FIXED_MTIME
                tar.addfile(info)
                continue
            data = path.read_bytes()
            info = tarfile.TarInfo(name.as_posix())
            info.size = len(data)
            info.mode = 0o644
            info.mtime = FIXED_MTIME
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def collect_members():
    members = []
    for base in ["cmd", "config", "wizard"]:
        members.append((base, None, 0o700))
        for path in sorted(SOURCE.joinpath(base).rglob("*")):
            name = path.relative_to(SOURCE).as_posix()
            if path.is_dir():
                members.append((name, None, 0o700))
            else:
                members.append((name, path.read_bytes(), 0o755 if base == "cmd" else 0o644))
    for name in ["ICON.PNG", "ICON_256.PNG", "LICENSE"]:
        members.append((name, SOURCE.joinpath(name).read_bytes(), 0o644))
    return members



def main():
    values = read_manifest()
    vendor = SOURCE / "app" / "vendor"
    if not (vendor / "cloudflare-mesh_amd64.deb").is_file():
        raise SystemExit("缺少 app/vendor/cloudflare-mesh_amd64.deb，请先运行 build/准备WARP客户端.py")
    if not (vendor / "cloudflare-mesh_amd64.deb.sha256").is_file():
        raise SystemExit("缺少 app/vendor/cloudflare-mesh_amd64.deb.sha256")

    app_tgz = build_app_tgz()
    values["checksum"] = hashlib.md5(app_tgz).hexdigest()
    manifest = "".join(f"{key.ljust(PAD_WIDTH)}= {value}\n" for key, value in values.items()).encode()

    DIST.mkdir(exist_ok=True)
    target = DIST / f"warp-gateway-{values['version']}.fpk"
    with tarfile.open(target, "w:gz", compresslevel=6) as tar:
        info = tarfile.TarInfo("app.tgz")
        info.size = len(app_tgz)
        info.mode = 0o644
        info.mtime = FIXED_MTIME
        tar.addfile(info, io.BytesIO(app_tgz))
        for name, data, mode in collect_members():
            info = tarfile.TarInfo(name)
            info.mode = mode
            info.mtime = FIXED_MTIME
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        info = tarfile.TarInfo("manifest")
        info.size = len(manifest)
        info.mode = 0o644
        info.mtime = FIXED_MTIME
        tar.addfile(info, io.BytesIO(manifest))

    print(f"安装包：{target}")
    print(f"SHA256：{hashlib.sha256(target.read_bytes()).hexdigest()}")

    with tarfile.open(target, "r:gz") as check:
        names = set(check.getnames())
        required = {"manifest", "app.tgz", "cmd/main", "cmd/install_callback", "cmd/uninstall_callback",
                    "config/privilege", "config/resource", "wizard/install", "ICON.PNG", "ICON_256.PNG"}
        missing = required - names
        if missing:
            raise SystemExit(f"包结构不完整：{sorted(missing)}")
        app = tarfile.open(fileobj=check.extractfile("app.tgz"), mode="r:gz")
        app_names = set(app.getnames())
        for expected in ["server/control.py", "server/web.py", "server/pac_server.py", "web/index.html",
                         "ui/config", "vendor/cloudflare-mesh_amd64.deb", "vendor/cloudflare-mesh_amd64.deb.sha256"]:
            if expected not in app_names:
                raise SystemExit(f"app.tgz 缺少 {expected}")
    print("包结构与必需文件校验通过。")
    return 0



if __name__ == "__main__":
    sys.exit(main())
