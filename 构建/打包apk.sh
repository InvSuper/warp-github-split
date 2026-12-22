#!/bin/sh
# 用 OpenWrt 官方 SDK 把 路由器套件/ 编译成 .apk
# 用法：sh 构建/打包apk.sh <target>，例如 sh 构建/打包apk.sh qualcommax/ipq60xx
# 说明：包内只有 shell 与 LuCI 前端文件，SDK 只负责按目标架构生成 apk 元数据。
set -eu

TARGET="${1:?用法: 打包apk.sh <target>，例如 x86/64、qualcommax/ipq60xx、ramips/mt7621}"
MIRROR="${SDK_MIRROR:-https://downloads.openwrt.org/snapshots}"
ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

echo "== 目标：$TARGET =="
curl -fsSL "$MIRROR/targets/$TARGET/" -o "$WORK/index.html"
SDK=$(grep -o 'openwrt-sdk-[^"]*\.tar\.zst' "$WORK/index.html" | head -1)
[ -n "$SDK" ] || { echo "在 $MIRROR/targets/$TARGET/ 没找到 SDK 包"; exit 1; }
echo "== SDK：$SDK =="

curl -fsSL "$MIRROR/targets/$TARGET/$SDK" -o "$WORK/sdk.tar.zst"
tar --zstd -xf "$WORK/sdk.tar.zst" -C "$WORK"
SDK_DIR=$(find "$WORK" -maxdepth 1 -type d -name 'openwrt-sdk-*' | head -1)
[ -n "$SDK_DIR" ] || { echo "SDK 解压失败"; exit 1; }

cp -r "$ROOT/路由器套件" "$SDK_DIR/package/luci-app-warp-split"

cd "$SDK_DIR"
make defconfig >/dev/null
make package/luci-app-warp-split/compile V=s -j"$(nproc 2>/dev/null || echo 2)"

APK=$(find "$SDK_DIR" -name '*.apk' -path '*luci-app-warp-split*' | head -1)
[ -n "$APK" ] || { echo "没有生成 apk，请查看上面的编译日志"; exit 1; }

mkdir -p "$ROOT/产物"
cp "$APK" "$ROOT/产物/"
echo "== 产物：$ROOT/产物/$(basename "$APK") =="
