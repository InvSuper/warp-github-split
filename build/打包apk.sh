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

# 下载封装：GitHub 托管 runner 到 downloads.openwrt.org / USTC 的长连接很不稳定
# （HTTP/2 报 92 PROTOCOL_ERROR，HTTP/1.1 传几十 MB 后中断，续传也卡在同一位置）。
# 因此改为按 Range 分块下载，每块 4MB 单独重试：断了只损失一块，代价可控。
MIRRORS="$MIRROR https://mirrors.ustc.edu.cn/openwrt/snapshots"
CHUNK=2097152      # 每块 2MB：单次连接越短，越不容易被中途掐断
CHUNK_TRY=8        # 每块在每个镜像上的重试次数（实际最多 8×镜像数 次）
PART="$WORK/.part"

# 取远端文件大小（content-length），带 -L 以跟随镜像跳转
remote_size() {
	for _base in $MIRRORS; do
		_sz=$(curl -fsSL --http1.1 --connect-timeout 20 -I "$_base$1" 2>/dev/null \
			| tr -d '\r' | awk 'tolower($1) == "content-length:" { print $2 }' | tail -1)
		if [ -n "$_sz" ]; then
			echo "$_sz"
			return 0
		fi
	done
	return 1
}

fetch_path() {
	_rel="$1"
	_out="$2"

	_len=$(remote_size "$_rel") || _len=""
	if [ -z "$_len" ]; then
		# 拿不到大小（如分块传输）时退回整文件下载
		for _base in $MIRRORS; do
			if curl -fsSL --http1.1 --connect-timeout 20 -o "$_out" "$_base$_rel"; then
				return 0
			fi
			echo "== 整文件下载失败（$_base），换镜像 =="
		done
		return 1
	fi
	if [ "$_len" = "0" ]; then
		echo "== 远端返回 0 字节：$_rel =="
		return 1
	fi
	echo "== 下载 $_rel：$_len 字节，每块 $CHUNK =="

	: > "$_out"
	_start=0
	while [ "$_start" -lt "$_len" ]; do
		_end=$((_start + CHUNK - 1))
		if [ "$_end" -ge "$_len" ]; then
			_end=$((_len - 1))
		fi
		_ok=0
		for _base in $MIRRORS; do
			_try=0
			while [ "$_try" -lt "$CHUNK_TRY" ]; do
				_try=$((_try + 1))
				if curl -fsSL --http1.1 --connect-timeout 20 --max-time 180 \
					--retry 2 --retry-delay 2 --retry-all-errors \
					-r "$_start-$_end" -o "$PART" "$_base$_rel"; then
					cat "$PART" >> "$_out"
					_ok=1
					break
				fi
				echo "== 分块 $_start-$_end 第 $_try 次失败（$_base）=="
				sleep 2
			done
			if [ "$_ok" = "1" ]; then
				break
			fi
		done
		if [ "$_ok" != "1" ]; then
			echo "== 分块 $_start-$_end 所有镜像均失败 =="
			rm -f "$PART"
			return 1
		fi
		_start=$((_end + 1))
	done

	rm -f "$PART"
	_final=$(wc -c < "$_out" | tr -d ' ')
	echo "== 下载完成：$_final / $_len 字节 =="
	[ "$_final" = "$_len" ]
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
