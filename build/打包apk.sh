#!/bin/sh
# 用 OpenWrt 官方 SDK 把 openwrt-package/ 编译成 .apk
# 用法：sh build/打包apk.sh <target> <arch>
#   例：sh build/打包apk.sh qualcommax/ipq60xx aarch64_cortex-a53
# 说明：包内只有 shell 与 LuCI 前端文件，SDK 只负责按目标架构生成 apk 元数据。
#      多架构产物必须带上架构名，否则同名文件在多任务汇总时会互相覆盖。
set -eu

TARGET="${1:?用法: 打包apk.sh <target> <arch>}"
ARCH="${2:?缺少第二个参数：目标架构，例如 x86_64、aarch64_cortex-a53}"
MIRROR="${SDK_MIRROR:-https://downloads.openwrt.org/snapshots}"
ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

echo "== 目标：$TARGET =="

# 下载封装：官方 CDN 上有两个坑——HTTP/2 会报 "curl: (92) PROTOCOL_ERROR"，
# HTTP/1.1 又可能传输中途断流（curl exit 18）。SDK 包有一两百 MB，断了白下。
# 处理方式：HTTP/1.1 + 断点续传（-C -）+ 每镜像 4 次重试 + 失败后切镜像。
MIRRORS="$MIRROR https://mirrors.ustc.edu.cn/openwrt/snapshots"

fetch_path() {
	_rel="$1"
	_out="$2"
	for _base in $MIRRORS; do
		rm -f "$_out"
		_i=0
		_prev=0
		while [ "$_i" -lt 5 ]; do
			_i=$((_i + 1))
			_have=$([ -f "$_out" ] && wc -c < "$_out" 2>/dev/null | tr -d ' ' || echo 0)
			echo "== 下载 $_rel（$_base）第 $_i 次，已有 ${_have} 字节 =="
			curl -fsSL --http1.1 --connect-timeout 20 --speed-limit 20480 --speed-time 30 \
				-C - -o "$_out" "$_base$_rel" && return 0
			_rc=$?
			_now=$([ -f "$_out" ] && wc -c < "$_out" 2>/dev/null | tr -d ' ' || echo 0)
			echo "== curl 退出码 $_rc，本次已到 ${_now} 字节 =="
			# 续传点固定在同一位置反复失败时，删掉重下，避免一直卡在同一点
			if [ "$_now" = "$_prev" ]; then
				echo "== 进度没有增长，丢弃已下载内容后重来 =="
				rm -f "$_out"
			fi
			_prev="$_now"
			sleep 5
		done
		echo "== 该镜像多次失败，切换下一个：$_base =="
	done

	# curl 全部失败时用 wget 再试一轮（它对长连接的处理与 curl 不同）
	command -v wget >/dev/null 2>&1 || return 1
	for _base in $MIRRORS; do
		rm -f "$_out"
		echo "== 改用 wget 下载（$_base）=="
		wget -q -c --tries=5 --timeout=30 --waitretry=5 -O "$_out" "$_base$_rel" && return 0
		echo "== wget 失败 =="
	done
	return 1
}

fetch_path "/targets/$TARGET/" "$WORK/index.html" || { echo "无法获取 SDK 索引：$TARGET"; exit 1; }
SDK=$(grep -o 'openwrt-sdk-[^"]*\.tar\.zst' "$WORK/index.html" | head -1)
[ -n "$SDK" ] || { echo "在 $MIRROR/targets/$TARGET/ 没找到 SDK 包"; exit 1; }
echo "== SDK：$SDK =="

fetch_path "/targets/$TARGET/$SDK" "$WORK/sdk.tar.zst" || { echo "SDK 下载失败"; exit 1; }
tar --zstd -xf "$WORK/sdk.tar.zst" -C "$WORK"
SDK_DIR=$(find "$WORK" -maxdepth 1 -type d -name 'openwrt-sdk-*' | head -1)
[ -n "$SDK_DIR" ] || { echo "SDK 解压失败"; exit 1; }

cp -r "$ROOT/openwrt-package" "$SDK_DIR/package/luci-app-warp-split"

cd "$SDK_DIR"
make defconfig >/dev/null
make package/luci-app-warp-split/compile V=s -j"$(nproc 2>/dev/null || echo 2)"

APK=$(find "$SDK_DIR" -name '*.apk' -path '*luci-app-warp-split*' | head -1)
[ -n "$APK" ] || { echo "没有生成 apk，请查看上面的编译日志"; exit 1; }

mkdir -p "$ROOT/产物"
VER=$(sed -n 's/^PKG_VERSION:=//p' "$ROOT/openwrt-package/Makefile")
REL=$(sed -n 's/^PKG_RELEASE:=//p' "$ROOT/openwrt-package/Makefile")
OUT="luci-app-warp-split_${VER}-r${REL}_${ARCH}.apk"
cp "$APK" "$ROOT/产物/$OUT"
echo "== 产物：$ROOT/产物/$OUT =="
