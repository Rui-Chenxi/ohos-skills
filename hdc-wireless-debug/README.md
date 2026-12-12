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

## 测试设备

文中所有数字都来自这台机器的实测：

| 项 | 值 |
|---|---|
| 型号 | `QXS-W00` |
| 系统 | HarmonyOS `7.0.0.130(SP8C00E130R6P5)` |
| API | 26 |
| ABI | `arm64-v8a` |
| hdc daemon | `Ver: 3.2.0f`，无线调试端口 `39887` |
| shell 域 | `uid=2000(shell)`，组含 `file_manager(1006)` |
| Python | 3.12.9（app bundle 内，无 C 扩展编译能力） |
| 验证范围 | 认证、单/多命令、`--host` 对端、双向传文件、装包链路（推 → bm → 清理） |

未验证：HarmonyOS 6.x 及更早版本（协议字段可能缺特性协商 TLV）、x86_64 鸿蒙、`AUTH_ENCRYPT`（TLS-PSK）模式。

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

传文件（本机 TCP 回环 + shell 域 `netcat`，双向）与装包：

```bash
python3 scripts/hdc_put.py "/本地/大文件.bin" "/data/local/tmp/大文件.bin"
python3 scripts/hdc_get.py "/data/local/tmp/大文件.bin" "./大文件.bin"

# 装 HAP：推送 → bm install → 清理，一步
python3 scripts/hdc_install_hap.py "/本地/app.hap"
```

| 操作 | 耗时 | 吞吐 |
|---|---|---|
| 推 1 GB | **3.5 s** | 291 MB/s |
| 拉 1 GB | **4.6 s** | 221 MB/s |
| 推 300 KB | 0.05 s | — |

其余参数：

| 参数 | 作用 |
|---|---|
| `--host` | 连局域网里的另一台设备（默认只连本机回环） |
| `--port` / `HDC_PORT` | 无线调试端口，默认 39887 |
| `--ver` / `HDC_VER` | daemon 版本串，默认 `Ver: 3.2.0f` |
| `--stream` | 边收边打印，长任务看进度 |
| `--rc` | 把远端退出码作为本进程退出码 |
| `-m` / `-q` | 同一会话多命令 / 不打印回显 |

## 装 HAP

```bash
python3 scripts/hdc_install_hap.py app.hap                    # 覆盖安装（默认带 -r）
python3 scripts/hdc_install_hap.py app.hap --no-replace       # 首次安装
python3 scripts/hdc_install_hap.py app.hap -w 300 --grant     # 等 300 s，装完授权限
python3 scripts/hdc_install_hap.py app.hap --keep             # 保留临时包排查
```

固定三段，退出码能定位到阶段：

| 退出码 | 含义 |
|---|---|
| 0 | 安装成功 |
| 1 | 认证失败（端口 / 密钥 / 授权窗） |
| 2 | 用法错误或本地文件不存在 |
| 3 | 传输校验不一致（本地与远端字节数不符） |
| 4 | `bm install` 失败 |

细节：

- 远端路径固定 `/data/local/tmp/hdc_<6位随机>.hap`：shell 域可写，bm 也读得到。
- 走的是和 `hdc_put.py` 同一条回环 TCP，3 MB 包 0.22 s。
- **包必须已签名**，否则 bm 报 `code:9568320 error: no signature file.`。签名在 DevEco 或 `hap-sign-tool` 里做，本仓库只负责传和装。
- `bm install` 失败时远端退出码**仍可能是 0**，脚本按输出里有没有 `successfully` 判定，失败原因（`code:` / `error:` 行）原样打印。
- 安装失败也会清理临时包，只有 `--keep` 例外。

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

## 性能

判定命令结束靠的是 daemon 的 `cmd=2` 结束帧，不是 socket 空闲超时。早期版本靠超时判定，
每条命令都要白白等满 `idle`——单条 40 秒、4 条 `-m` 133 秒。改成帧驱动之后：

| | 旧（超时判定） | 现（结束帧驱动） |
|---|---|---|
| 单条命令 | 40 s | **0.41 s** |
| 4 条 `-m` | 133 s | **0.49 s** |

做这个改动时必须同时处理「`AUTH_OK` 之后 daemon 还会发收尾帧」：不排空的话第一条命令
会读到残留帧直接「结束」，输出整体错位一格。脚本用 `drain()` + `select(...,0)` 排空，
`recv_frames(carry=...)` 跨调用保留半帧。

## 重要边界

**shell 域不等于你的进程域。** 只有通过 `hdc_shell.py` 发出去的命令才是 `u:r:sh:s0`；你本机跑的脚本仍然在应用沙箱里。所以"shell 能写 U 盘"不代表脚本可以 `cp` 过去 —— 要写就把命令交给 `hdc_shell.py` 执行。

**没有 root。** `/proc/partitions`、`/dev/block`、`/mnt/share` 在 shell 域同样被 SELinux 拒绝。它解决的是"权限位不够"，不是"系统级不可见"。

**少发连接。** 每次新连接都可能触发授权确认。批量操作用 `-m` 一次连完。

**不支持加密信道。** 若 daemon 要求 `AUTH_ENCRYPT`（TLS-PSK），本项目直接失败 —— 该模式未实现。

## 与 App 版的差别

手机上做同一件事的还有 [EriDeLee/harmony-hdc](https://github.com/EriDeLee/harmony-hdc)（ArkTS 写成 HAP，2026-08 起，3.5 个月开发）。它比本项目多两块：**交互式 shell**（流式输出、Ctrl+C、终端控制码解析、80 列重画）和**真 FILE 通道**（32 KB/帧 + 16 帧滑窗）。对端设备两边都支持。

本项目选的是另一条路：

| | 本项目 | App 版 |
|---|---|---|
| 上手 | `python3 scripts/hdc_shell.py "id"` | 编译 HAP → 签名 → 安装 → 点授权弹窗 |
| 调用方式 | 管道、其他脚本、AI Agent | 人在 UI 上点（或它内置的 AGENT） |
| 交互式终端 | ✗ 单命令 / `-m` 多命令 | ✓ |
| 传文件 | ✓ 回环 TCP，291 MB/s（1 GB 3.5 s），非 hdc FILE 协议 | ✓ 真 FILE 通道（32 KB/帧滑窗） |
| 装应用 | ✓ `hdc_install_hap.py` 一条命令（推 + `bm install` + 清理 + 分阶段退出码） | ✓ 系统选择器挑 .hap |
| 连对端设备 | ✓ `--host` | ✓ |
| 协议文档 | ✓ `references/protocol.md`（帧格式、字段号、错误码） | 散在源码里 |
| License | MIT | 未声明 |

**要人手操作、要终端，用 App 版。要嵌进自动化、要 Agent 直接调，用这个。**

## 文件

```
scripts/hdc.py              协议层：HW 帧头、protobuf 编解码、TLV
scripts/hdc_shell.py        连接 + 三轮认证 + 执行（-m 多命令同会话）
scripts/hdc_put.py          推文件：回环 TCP + netcat，wc -c 回读校验
scripts/hdc_get.py          拉文件：先问大小再按长度收，.part 落到最终名
scripts/hdc_install_hap.py  装包：推送 + bm install + 清理，分阶段退出码
references/protocol.md      帧格式、authType 枚举、错误码、SELinux 面
```

密钥默认在 `~/.harmony/hdckey`（私钥）与 `.pub`。缺失时先在 PC 上 `hdc keygen` 再推过来，本项目不生成密钥。

## License

[MIT](../LICENSE)
