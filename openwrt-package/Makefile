include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-warp-split
PKG_VERSION:=1.3.6
PKG_RELEASE:=1
PKG_LICENSE:=MIT
PKG_MAINTAINER:=InvSuper <https://github.com/InvSuper>

include $(INCLUDE_DIR)/package.mk

define Package/luci-app-warp-split
  SECTION:=luci
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=WARP 分流（GitHub 走 NAS 代理）
  DEPENDS:=+luci-base +redsocks2 +curl +nftables
endef

define Package/luci-app-warp-split/description
  把局域网访问 GitHub 的流量用 nftables 重定向到本机 redsocks2，
  再由 redsocks2 交给 NAS 上 Cloudflare WARP 提供的 SOCKS5。
  代理不可用时看门狗自动放行直连，恢复后自动接回。
endef

define Package/luci-app-warp-split/conffiles
/etc/config/ghproxy
endef

# 纯脚本包，没有需要编译的内容
define Build/Compile
endef

define Package/luci-app-warp-split/install
	$(INSTALL_DIR) $(1)/etc/config
	$(INSTALL_CONF) ./files/etc/config/ghproxy $(1)/etc/config/ghproxy
	$(INSTALL_DIR) $(1)/etc/init.d
	$(INSTALL_BIN) ./files/etc/init.d/ghproxy $(1)/etc/init.d/ghproxy
	$(INSTALL_BIN) ./files/etc/init.d/ghproxy-redsocks $(1)/etc/init.d/ghproxy-redsocks
	$(INSTALL_BIN) ./files/etc/init.d/ghproxy-watchdog $(1)/etc/init.d/ghproxy-watchdog
	$(INSTALL_DIR) $(1)/etc/uci-defaults
	$(INSTALL_BIN) ./files/etc/uci-defaults/90-ghproxy $(1)/etc/uci-defaults/90-ghproxy
	$(INSTALL_DIR) $(1)/usr/bin
	$(INSTALL_BIN) ./files/usr/bin/ghproxy-action.sh $(1)/usr/bin/ghproxy-action.sh
	$(INSTALL_BIN) ./files/usr/bin/ghproxy-guard $(1)/usr/bin/ghproxy-guard
	$(INSTALL_BIN) ./files/usr/bin/ghproxy-refresh $(1)/usr/bin/ghproxy-refresh
	$(INSTALL_BIN) ./files/usr/bin/ghproxy-status.sh $(1)/usr/bin/ghproxy-status.sh
	$(INSTALL_BIN) ./files/usr/bin/ghproxy-watchdog $(1)/usr/bin/ghproxy-watchdog
	$(INSTALL_BIN) ./files/usr/bin/ghproxy-notify $(1)/usr/bin/ghproxy-notify
	$(INSTALL_DIR) $(1)/www/luci-static/resources/view/ghproxy
	$(INSTALL_DATA) ./files/www/luci-static/resources/view/ghproxy/status.js $(1)/www/luci-static/resources/view/ghproxy/status.js
	$(INSTALL_DIR) $(1)/usr/share/luci/menu.d
	$(INSTALL_DATA) ./files/usr/share/luci/menu.d/luci-app-warp-split.json $(1)/usr/share/luci/menu.d/luci-app-warp-split.json
	$(INSTALL_DIR) $(1)/usr/share/rpcd/acl.d
	$(INSTALL_DATA) ./files/usr/share/rpcd/acl.d/luci-app-warp-split.json $(1)/usr/share/rpcd/acl.d/luci-app-warp-split.json
	$(INSTALL_DIR) $(1)/lib/upgrade/keep.d
	$(INSTALL_DATA) ./files/lib/upgrade/keep.d/luci-app-warp-split $(1)/lib/upgrade/keep.d/luci-app-warp-split
endef

define Package/luci-app-warp-split/postinst
#!/bin/sh
# 首次安装时执行一次初始化；升级时该脚本已被删除，跳过即可，避免报 not found
[ -n "$${IPKG_INSTROOT}" ] || { [ -x /etc/uci-defaults/90-ghproxy ] && { /etc/uci-defaults/90-ghproxy; rm -f /etc/uci-defaults/90-ghproxy; }; /etc/init.d/ghproxy-watchdog enable >/dev/null 2>&1; /etc/init.d/ghproxy-watchdog start >/dev/null 2>&1; }
exit 0
endef

# 卸载即还原：停服务、删规则与定时任务、清 dnsmasq 地址集、
# 恢复安装前被停用的 redsocks2 实例，最后重载防火墙。
define Package/luci-app-warp-split/postrm
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || {
	/etc/init.d/ghproxy-watchdog stop >/dev/null 2>&1
	/etc/init.d/ghproxy-watchdog disable >/dev/null 2>&1
	/etc/init.d/ghproxy-redsocks stop >/dev/null 2>&1
	/etc/init.d/ghproxy-redsocks disable >/dev/null 2>&1
	/etc/init.d/ghproxy stop >/dev/null 2>&1
	/etc/init.d/ghproxy disable >/dev/null 2>&1
	rm -f /etc/nftables.d/30-github-proxy.nft
	sed -i '/#WARP-SPLIT-BEGIN/,/#WARP-SPLIT-END/d' /etc/crontabs/root 2>/dev/null
	sed -i '/ghproxy-guard/d;/ghproxy-refresh/d;/cron\.beat/d' /etc/crontabs/root 2>/dev/null
	rm -f /usr/bin/ghproxy-watchdog /var/log/ghproxy-watchdog.log /var/run/cron.beat /var/run/cron.restart.ts
	rm -f /usr/bin/ghproxy-notify /var/log/ghproxy-notify.log
	/etc/init.d/cron restart >/dev/null 2>&1
	for s in $$(uci show dhcp 2>/dev/null | sed -n "s/^dhcp\.\([^.]*\)\.name='gh[46]'/\1/p"); do
		uci -q delete "dhcp.$$s"
	done
	uci -q commit dhcp
	rm -f /etc/config/ghproxy
	/etc/init.d/dnsmasq restart >/dev/null 2>&1
	/etc/init.d/redsocks2 enable >/dev/null 2>&1
	/etc/init.d/redsocks2 start >/dev/null 2>&1
	fw4 restart >/dev/null 2>&1
}
exit 0
endef

$(eval $(call BuildPackage,luci-app-warp-split))
