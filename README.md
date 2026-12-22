# WARP 分流（fnOS + OpenWrt 双设备）

把局域网里访问 **GitHub** 的流量挑出来，送给 Cloudflare WARP 出口；其余流量照旧直连。
一台飞牛 NAS 负责 WARP 出口，一台 OpenWrt 路由器负责「挑流量」，两边各装一个包就好。

- NAS 侧：`warp-gateway-<版本>.fpk`（飞牛 fnOS 应用，自带 Cloudflare 官方无 GUI 客户端）
- 路由器侧：`luci-app-warp-split_<版本>-r<修订>_<架构>.apk`（ImmortalWRT / OpenWrt，LuCI 里多一个「GitHub 分流」页面）

> 适合人群：GitHub 网页/API 经常转圈、但不想让整台路由器走全局代理，且**有多台设备或装不了客户端的设备**的人。
> 如果只有一台电脑要上 GitHub，直接在本机装客户端更省事，见 [部署指南](docs/部署指南.md) 的「只有一台设备？先别装这套」。

---

## 一、它解决什么问题

GitHub 直连时好时坏：打开仓库、拉代码、看图片经常等几十秒甚至报错。
Cloudflare WARP 能通，但把整网流量都塞进 WARP 会拖慢内网、影响其他服务，也不适合长期全局挂着。

所以这套东西只做一件事：**只把 GitHub 相关域名送去 WARP，其他一律直连。**

## 二、两台设备各自干什么

| 设备 | 装什么 | 作用 |
| --- | --- | --- |
| 飞牛 fnOS NAS（x86_64） | `warp-gateway` fpk | 安装/接管 Cloudflare WARP，对外提供 SOCKS5、HTTP 代理和 PAC，带一个网页管理页 |
| OpenWrt / ImmortalWRT 路由器 | `luci-app-warp-split` apk | 用 nftables 把 GitHub 域名的流量重定向到本机 redsocks2，再由它转给 NAS |

## 三、原理（一张图）

```
 电脑 / 手机
     │  ① DNS 查询 github.com
     ▼
 路由器 dnsmasq ──② 解析结果写入地址集 gh4 / gh6
     │
     │  ③ 命中地址集的 80/443 流量
     ▼
 nftables(prerouting) ──重定向──▶ redsocks2 127.0.0.1:12345
     │                                    │
     │  未命中：直接放行                     │ ④ SOCKS5
     ▼                                    ▼
   正常上网                        NAS 192.168.1.100:40001
                                          │
                                          ▼
                                   Cloudflare WARP ──▶ GitHub
```

四个关键点：

1. **靠 DNS 结果划分流量**：dnsmasq 把 `github.com` 等域名的解析结果写进 nft 地址集，所以「哪些 IP 属于 GitHub」是自动跟着 DNS 走的，不用手工维护 IP 列表。
2. **只看目标地址，不看进程**：手机、电视、电脑都统一生效，客户端不用装任何东西。
3. **强制走 TCP**：规则里丢弃指向 GitHub 的 UDP/443（QUIC），避免浏览器绕开重定向。
4. **有看门狗**：每 2 分钟探测一次 NAS 代理，连续失败就临时放开直连；恢复后自动接回，不会因为 NAS 关机让你彻底上不了 GitHub。

## 四、为什么不全放在路由器里

这是最常被问的问题，四个现实原因：

1. **WARP 客户端跑不起来**：Cloudflare 的 WARP 客户端是 Debian 的 `.deb`，路由器既没有对应架构的包，也没有 systemd 和它的运行依赖。路由器上只能用第三方 WireGuard 实现去「模仿」WARP，注册、MASQUE、协议协商都得自己折腾，版本一变就容易失效。让 NAS 用官方客户端，稳定、省心。
2. **路由器是全家网络的总闸**：它还要负责拨号、DHCP、WiFi、转发。WARP 是加密隧道，CPU 开销不小，塞进路由器会连累全家上网；NAS 的算力闲着也是闲着。
3. **故障影响面不同**：路由器上多一个进程就多一个「全家断网」的可能。现在路由器上只有几十 KB 的脚本和几条 nft 规则，最坏情况是 GitHub 不走代理，其他一切正常。
4. **改动最小**：想换一台跑 WARP 的机器，路由器上只要改一个 NAS 地址；想换路由器，NAS 侧完全不用动。

## 五、会不会影响原来的网络

不会改动你已有的网络配置，具体来说：

- 路由器侧只**新增**自己命名的对象：nft 地址集 `gh4` / `gh6`、链 `ghproxy_dstnat` / `ghproxy_dstnat6` / `ghproxy_quic`，以及一份由脚本生成的 `/etc/nftables.d/30-github-proxy.nft`；不修改既有规则和默认策略。
- 安装时会额外在 dnsmasq 里加两个地址集段、在 `/etc/crontabs/root` 里加两条定时任务（看门狗、地址集刷新），卸载时一并删除。
- 只对「配置里列出的域名」生效，其他网站、内网地址、局域网互访全部直连。
- 关闭开关或卸载软件包，规则文件和定时任务一起删除，网络立即回到安装前的状态。
- NAS 侧只监听 SOCKS5 / HTTP / PAC 三个端口，不改系统全局路由、不接管默认网关、不动宿主机的 nftables/iptables 策略；WARP 只作为本地代理运行。
- 卸载 fpk 时会完整还原：移除套件服务与配置、还原安装前的 systemd 服务与 privoxy/PAC 文件，并卸掉本套件自己安装的 WARP 客户端与依赖（安装前就有的不受影响）。

## 六、快速上手

**准备**：NAS 与路由器在同一局域网；NAS 能上网（首次安装会从 Cloudflare 官方源装客户端）。

1. 到 Releases 下载两个包：
   - `warp-gateway-x.y.z.fpk`
   - `luci-app-warp-split_1.2.1-r1_<架构>.apk`（架构选你路由器的，查看方法：`opkg print-architecture` 或 `apk --print-arch`）
2. **NAS**：应用中心 → 手动安装 → 选 fpk → 设置 10 位以上管理密码。
   装完打开 `http://NAS的IP:18080`，确认「WARP 已连接」。
3. **路由器**：把 apk 传到路由器后安装：
   ```sh
   apk add --allow-untrusted /tmp/luci-app-warp-split_*.apk
   ```
   然后进 LuCI →「服务」→「GitHub 分流」，把 **NAS 地址** 改成你的 NAS IP，点「保存并应用」。
4. 回页面点「测试代理」，看到「NAS 代理可用」即成功；客户端清一下 DNS 缓存再打开 GitHub。

详细步骤、端口说明、排错见 [docs/部署指南.md](docs/部署指南.md)。

## 七、默认端口

| 端口 | 位置 | 用途 |
| --- | --- | --- |
| 18080 | NAS | 网页管理页 |
| 40000 | NAS（仅 127.0.0.1） | WARP 客户端本地代理 |
| 40001 | NAS | 对外 SOCKS5（路由器连它） |
| 40002 | NAS | 对外 HTTP 代理（给浏览器/系统用） |
| 8800 | NAS | PAC 文件 `http://NAS:8800/github.pac` |
| 12345 / 12346 | 路由器 | redsocks2 本地 IPv4 / IPv6 入口 |

端口都能在两端页面上改，改完记得两边对上。

## 八、用别的设备或网络怎么办

这套逻辑本身不绑定飞牛和 OpenWrt：

- 任何能跑 Cloudflare WARP 并开放 SOCKS5 的机器都能当「出口端」（群晖、Linux 小主机、Docker 里的 Debian 都行）。
- 任何能跑 nftables 的 Linux 网关都能当「分流端」（软路由、旁路由、迷你主机）。
- 把本仓库和这段说明丢给 AI，告诉它你的设备型号、网段和想分流的域名，让它照着改是最省事的方式。

## 九、目录结构

```
fnos-app/       飞牛 fpk 的源码（Python 标准库 + 原生 HTML，无第三方依赖）
openwrt-package/     OpenWrt 软件包源码（init 脚本 + LuCI 页面）
build/           打包脚本（fpk 自建；apk 用 OpenWrt SDK）
docs/           原理、部署、免责声明
.github/        打 tag 自动编译并发布 Release
```

## 十、免责声明

- 本项目仅供学习与技术研究使用，请遵守你所在地的法律法规，以及 Cloudflare 的服务条款。
- 不承诺任何可用性、速度或稳定性；WARP 的线路、带宽与准入由 Cloudflare 决定，本项目不会提升其带宽。
- 本仓库**不包含** Cloudflare 的客户端二进制：构建 fpk 时从 Cloudflare 官方软件源下载并校验 SHA256，版权归 Cloudflare 所有。
- 使用本项目造成的任何直接或间接后果由使用者自行承担。

完整声明见 [docs/免责声明.md](docs/免责声明.md)。

## 十一、许可

本项目代码以 MIT 许可发布，详见 [LICENSE](LICENSE)。
