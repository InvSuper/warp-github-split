#!/usr/bin/env python3
"""从 Cloudflare 官方软件源取无 GUI 版 WARP 客户端（cloudflare-mesh），放进fnos-app/app/vendor。

不把 Cloudflare 的二进制提交进本仓库：构建时现取、现校验，包里只保留本次构建用到的版本。
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

INDEX = "https://pkg.cloudflareclient.com/dists/bookworm/main/binary-amd64/Packages"
BASE = "https://pkg.cloudflareclient.com/"
ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "fnos-app" / "app" / "vendor"


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "warp-github-split-build"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def parse_index(text):
    for stanza in text.replace("\r\n", "\n").split("\n\n"):
        fields = {}
        for line in stanza.splitlines():
            if line.startswith(" ") or ":" not in line:
                continue
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
        if fields.get("Package") == "cloudflare-mesh":
            return fields
    raise SystemExit("官方索引里没有找到 cloudflare-mesh，可能上游改了包名")


def main():
    fields = parse_index(fetch(INDEX).decode("utf-8", errors="replace"))
    expected = fields["SHA256"].lower()
    print(f"官方最新版本：{fields['Version']}（{fields['Size']} 字节）")

    VENDOR.mkdir(parents=True, exist_ok=True)
    target = VENDOR / "cloudflare-mesh_amd64.deb"
    if len(sys.argv) > 1:
        source = Path(sys.argv[1])
        target.write_bytes(source.read_bytes())
        print(f"使用本地文件：{source}")
    else:
        print(f"下载：{BASE}{fields['Filename']}")
        target.write_bytes(fetch(BASE + fields["Filename"]))

    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    if actual != expected:
        raise SystemExit(f"校验失败：期望 {expected}，实际 {actual}")
    (VENDOR / "cloudflare-mesh_amd64.deb.sha256").write_text(actual + "\n", encoding="ascii")
    print(f"已放入：{target}")
    print(f"已写入校验值：{actual}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
