#!/bin/sh
# LuCI 页面调用的动作脚本：test / enable / disable / reload / refresh

. /lib/functions.sh
config_load ghproxy
config_get nas_host main nas_host '192.168.1.100'
config_get nas_port main nas_port '40001'

# 动作执行后清掉「当前路径」缓存，让页面立即重新探测
rm -f /var/run/ghproxy.mode

case "$1" in
test)
	if curl -s -o /dev/null --max-time 10 --socks5-hostname "$nas_host:$nas_port" https://api.github.com/zen; then
		echo "NAS 代理可用：SOCKS5 $nas_host:$nas_port 正常"
	else
		echo "NAS 代理不可用：请检查 $nas_host 上的 WARP / SOCKS 服务"
		exit 1
	fi
	;;
enable)
	uci set ghproxy.main.enabled='1'
	uci commit ghproxy
	rm -f /var/run/ghproxy.down /var/run/ghproxy.fails
	/etc/init.d/ghproxy reload
	/etc/init.d/ghproxy-redsocks restart
	echo "已启用 GitHub 分流（IPv4 + IPv6）"
	;;
disable)
	uci set ghproxy.main.enabled='0'
	uci commit ghproxy
	/etc/init.d/ghproxy reload
	touch /var/run/ghproxy.down
	echo "已关闭 GitHub 分流，流量恢复直连"
	;;
reload)
	/etc/init.d/ghproxy reload
	/etc/init.d/ghproxy-redsocks restart
	# fw4 重建会清空地址集，这里立刻补一次，避免页面上显示 0
	/usr/bin/ghproxy-refresh >/dev/null 2>&1
	echo "配置已应用，服务已重启"
	;;
refresh)
	/usr/bin/ghproxy-refresh
	echo "地址集已刷新"
	;;
rebuild)
	# 清空后用当前 DNS 结果重新填充，用于清掉混进来的污染 IP
	nft flush set inet fw4 gh4 2>/dev/null
	nft flush set inet fw4 gh6 2>/dev/null
	/usr/bin/ghproxy-refresh
	echo "地址集已清空并按当前解析重建"
	;;
*)
	echo "未知动作: $1"
	exit 1
	;;
esac
