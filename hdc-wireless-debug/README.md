# hdc-wireless-debug

从 HarmonyOS 设备**本机**直连自己的 hdc 无线调试端口，拿到 `uid=2000(shell)` 的 shell 域，绕开应用沙箱的权限限制。

不需要 PC，不需要 `hdc` 二进制，不需要 ADB。纯 Python，标准库 + 系统自带的 `openssl`。

## 解决什么问题

鸿蒙的应用沙箱（`u:r:develop_tools_hap:s0`）在几件事上是硬墙：

| 操作 | 应用沙箱 | shell 域（本项目） |
|---|---|---|
| 写外接 U 盘 `/storage/External/<id>` | ✗ `EPERM`（目录 0771，属组 `file_manager(1006)`，app uid 只有 `x`） | ✓ |
| 读 `/data/service`、`/storage/media` | ✗ | ✓ 部分路径 |
| `exec` `/storage` 下的 ELF | ✗ `EPERM`（rc=126） | 仍受 `/system/bin` 白名单限制 |
| `sudo` / `su` / root | 无 | **无** |

系统里没有 `sudo`、没有 `su`，权限位看起来"有 `x` 就能进"但实际写不了。设备的 hdc daemon 监听在 `127.0.0.1:<port>`，只要连上并通过认证，就能以 shell 身份执行命令 —— 于是"绕开权限"这件事变成了"绕开认证"。

## 快速开始

前提：设备「开发者选项 → 无线调试」已开启，端口号在设置页显示（默认 `39887`，每台机器不同，会变）。

```bash
# 单条命令
python3 scripts/hdc_shell.py "id"
# → uid=2000(shell) gid=2000(shell) groups=2000,1006(file_manager),1007(log),1097,3009 context=u:r:sh:s0

# 同一会话跑多条（避免反复重连、反复弹授权）
python3 scripts/hdc_shell.py -m "id" "ls /storage/External" "df -h"

# 换端口
python3 scripts/hdc_shell.py --port 39887 "mount"
```

往设备推文件（hdc 文件传输协议未实现，走 base64 分块）：

```bash
python3 scripts/hdc_put.py "/本地/文件" "/目标/路径"
```

## 认证：三轮握手，每轮都有坑

```
1. AUTH_NONE(0)      + TLV supportfeatures/authtype  →  AUTH_PUBLICKEY(3)，下发 token
2. AUTH_PUBLICKEY(3) + buf = hostname + "\x0c" + PEM →  命中白名单 → AUTH_SIGNATURE(2)
3. AUTH_SIGNATURE(2) + buf = base64(RSA-PSS-SHA512(token)) → AUTH_OK(4)
```

四条要命的细节，少一条就失败：

1. **版本串必须带 `Ver: ` 前缀**。`b"Ver: 3.2.0f"` 可以，`b"3.2.0f"` 报 `E000001 版本太低`。
2. **PEM 必须恰好 625 字节**。用 `open(...).read()`，**不要 `strip()`** —— 少一个尾换行变 624，白名单按长度校验失败，表现是"每次都重新弹授权窗"。
3. **签名必须 RSA-PSS + SHA512 + `saltlen=digest`**。PKCS1v15 或 SHA256 一律 `E000010 Auth failed`。
4. **每轮 `sessionId` 都要变**。重复 sid 会被 daemon 直接断连，且收不到任何响应 —— 看起来像网络问题，其实是重放保护。

另外：真机只接受 `PayloadHead` 帧（11 字节头 + protobuf + 载荷）。开源实现（hdc-rs / hdc-js）里那套 108 字节 `ChannelHandShake` 在 HarmonyOS 7 上会被判非法直接踢掉，不要照抄。

协议细节（帧格式、protobuf 字段编号、TLV 布局、错误码、SELinux 边界）见 [references/protocol.md](references/protocol.md)。

## 重要边界

**shell 域不等于你的进程域。** 只有通过 `hdc_shell.py` 发出去的命令才是 `u:r:sh:s0`；你本机跑的脚本仍然在应用沙箱里。所以"shell 能写 U 盘"不代表脚本可以 `cp` 过去 —— 要写就把命令交给 `hdc_shell.py` 执行。

**没有 root。** `/proc/partitions`、`/dev/block`、`/mnt/share` 在 shell 域同样被 SELinux 拒绝。它解决的是"权限位不够"，不是"系统级不可见"。

**少发连接。** 每次新连接都可能触发授权确认。批量操作用 `-m` 一次连完。

## 文件

```
scripts/hdc.py         协议层：HW 帧头、protobuf 编解码、TLV
scripts/hdc_shell.py   连接 + 三轮认证 + 执行（-m 多命令同会话）
scripts/hdc_put.py     base64 分块写文件，末尾 wc -c 回读校验
references/protocol.md 帧格式、authType 枚举、错误码、SELinux 面
```

密钥默认在 `~/.harmony/hdckey`（私钥）与 `.pub`。缺失时先在 PC 上 `hdc keygen` 再推过来，本项目不生成密钥。

## License

[MIT](../LICENSE)
