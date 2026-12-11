---
name: hdc-wireless-debug
description: 从 HarmonyOS / OpenHarmony 设备本机用纯 Python 连自己的 hdc 无线调试端口，拿到 shell 域（uid=2000 shell / file_manager 组）执行命令。当应用沙箱缺权限——写外接 U 盘、读 /data/service 或 /mnt、需要 root 域可见的挂载信息、跑 system/bin 下的调试工具、排查"应用域做不了但 shell 能行"的操作时使用。不需要 PC、不需要 hdc 二进制、不需要 ADB。触发词：hdc、无线调试、shell 域、沙箱权限不足、写U盘失败、EPERM、uid 2000。
agent_created: true
---

# hdc 无线调试（设备本机自连，纯 Python）

HarmonyOS 的 hdc daemon 监听 `127.0.0.1:<port>`（无线调试默认 `39887`）。用本 skill 的脚本直连本机回环即可拿到 **shell 域**，绕开应用沙箱的 exec / 写盘限制。

> 关键前提：设备「开发者选项 → 无线调试」已开启，且本机公钥已写入 daemon 白名单（用户点过一次「始终信任」）。

## 一分钟上手

```bash
SKILL=/storage/Users/currentUser/.workbuddy/skills/hdc-wireless-debug

# 单条
python3 $SKILL/scripts/hdc_shell.py "id"
# → uid=2000(shell) gid=2000(shell) groups=2000,1006(file_manager),1007(log),1097,3009 context=u:r:sh:s0

# 同一会话跑多条（避免反复重连）
python3 $SKILL/scripts/hdc_shell.py -m "id" "ls /storage/External" "df -h"

# 换端口
python3 $SKILL/scripts/hdc_shell.py --port 39887 "mount"
```

脚本自带认证握手，**不需要** `hdc` 二进制，老板 `hdc`（PC 版）连不上也不影响。

## 端口与版本来源

| 项 | 取法 | 实测值 |
|---|---|---|
| 端口 | 设置里无线调试页显示的端口 | 39887（会变，用户机器上碰到过 35557） |
| daemon 版本 | `python3 hdc_shell.py "param get const.hdc.version"` | `Ver: 3.2.0f` |

端口错了表现为 connect 直接失败或握手超时，不是认证错误。**先确认端口再排查认证。**

## 能做什么 / 不能做什么

| 能力 | 应用沙箱（默认 Bash） | shell 域（本 skill） |
|---|---|---|
| `exec` `/storage` 下的 ELF | ✗ EPERM | ✓ 同 `/system/bin` 白名单仍受限 |
| 写外接 U 盘 `/storage/External/<id>` | ✗ 只有 `x` 权限 | ✓ 组内 `file_manager(1006)` 可写 |
| 读 `/data/service`、`/storage/media` | ✗ | ✓ 部分路径 |
| 读 `/proc/partitions`、`/dev/block`、`/mnt/share` | ✗ | ✗（SELinux 拒绝，不是权限位问题） |
| 写 `Download/` | ✓ | ✓ |
| `sudo` / `su` / root | 无 | 无 |

**shell 域 ≠ 你的进程域。** 只有通过 `hdc_shell.py` 发出去的命令才是 shell 域；本机 `Bash` 工具跑的任何东西仍然在应用沙箱里。所以「shell 能写 U 盘」不意味着脚本可以 `cp` 过去——要写就得把命令交给 `hdc_shell.py` 执行。

## 往设备上推文件（无 sftp 时）

hdc 的文件传输协议本 skill 未实现，走 shell + base64 分块：

```bash
# 分块 base64 追加，避开 argv 长度限制
python3 $SKILL/scripts/hdc_put.py "/本地/文件" "/目标/路径"
```

大文件不划算（base64 膨胀 33%，且 shell 每次往返有开销）。几百 KB 以内可用；再大就走 `Download/` 让用户自己拷。

## 认证流程（改脚本前必读）

三次握手，全部用同一 `sessionId`：

| 轮次 | 发 | 收 |
|---|---|---|
| 1 | `authType=0 (AUTH_NONE)` + TLV `supportfeatures` `authtype` | `AUTH_PUBLICKEY(3)`，会话内生成 token |
| 2 | `authType=3` + `buf = hostname + "\x0c" + PEM` | 命中白名单 → `AUTH_SIGNATURE(2)` + `buf = token`；未命中 → 设备弹窗 |
| 3 | `authType=2` + `buf = base64(RSA-PSS-SHA512(token))` | `AUTH_OK(4)` |

## 踩坑速查

1. **版本串必须带 `Ver: ` 前缀**（`b"Ver: 3.2.0f"`）。只写 `3.2.0f` 报 `E000001 版本太低`。
2. **公钥 PEM 必须恰好 625 字节**。`open(...).read()` 不要 `strip()`——少一个尾换行变 624 字节，daemon 白名单按长度校验失败，于是**每次都重新弹窗**。用户抱怨「一直弹窗」先查这个。
3. **签名必须 RSA-PSS + SHA512 + `saltlen=digest`**。PKCS1v15 或 SHA256 一律 `E000010 Auth failed`。
4. **每轮 `sessionId` 都要变**。重复 sid 会被 daemon 直接断连，表现为收不到任何响应。
5. **真机只接受 PayloadHead 帧**。`developtools_hdc` 里那套 108 字节 `ChannelHandShake` 在 HarmonyOS 7 上会被判非法直接踢掉，别照抄。
6. **首轮要带特性协商 TLV**（`supportfeatures` / `authtype`），否则被判 `not support conn validation`。
7. **TLV 的 tag 和长度字段都占 16 字节**（空格右填充），不是变长。
8. 签名走 `/system/bin/openssl`（设备自带 3.0.9），别指望 Python `cryptography` 在这台机器上装得上。

## 复用注意

- **少发**：每次新连接都可能触发授权确认。批量操作用 `-m` 一次连完，别一命令一连。
- 密钥在 `~/.harmony/hdckey`（私钥）+ `.pub`。缺失时先在 PC 上 `hdc keygen` 再推过来，本 skill 不生成密钥。

协议细节（帧格式、protobuf 字段、TLV 布局）见 `references/protocol.md`。
