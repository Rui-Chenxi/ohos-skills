---
name: hdc-wireless-debug
description: 从 HarmonyOS / OpenHarmony 设备本机用纯 Python 连自己的 hdc 无线调试端口，拿到 shell 域（uid=2000 shell / file_manager 组）执行命令。当应用沙箱缺权限——写外接 U 盘、读 /data/service 或 /mnt、需要 root 域可见的挂载信息、跑 system/bin 下的调试工具、排查"应用域做不了但 shell 能行"的操作时使用。不需要 PC、不需要 hdc 二进制、不需要 ADB。也用于在应用沙箱与 shell 域之间传文件（走本机 TCP 回环，1 GB 约 3.5 秒）。触发词：hdc、无线调试、shell 域、沙箱权限不足、写U盘失败、EPERM、uid 2000、传文件到U盘。
agent_created: true
---

# hdc 无线调试（设备本机自连，纯 Python）

HarmonyOS 的 hdc daemon 监听 `127.0.0.1:<port>`（无线调试默认 `39887`）。用本 skill 的脚本直连本机回环即可拿到 **shell 域**，绕开应用沙箱的 exec / 写盘限制。

> 关键前提：设备「开发者选项 → 无线调试」已开启，且本机公钥已写入 daemon 白名单（用户点过一次「始终信任」）。

> 测试设备：`QXS-W00` / HarmonyOS `7.0.0.130(SP8C00E130R6P5)` / API 26 / `arm64-v8a` /
> daemon `Ver: 3.2.0f`。其他版本握手参数可能不同（`--ver` 可覆盖）。

## 一分钟上手

```bash
SKILL=/storage/Users/currentUser/.workbuddy/skills/hdc-wireless-debug

# 单条
python3 $SKILL/scripts/hdc_shell.py "id"
# → uid=2000(shell) gid=2000(shell) groups=2000,1006(file_manager),1007(log),1097,3009 context=u:r:sh:s0

# 同一会话跑多条（避免反复重连）
python3 $SKILL/scripts/hdc_shell.py -m "id" "ls /storage/External" "df -h"

# 换端口 / 连另一台设备 / 流式看长任务 / 透传退出码
python3 $SKILL/scripts/hdc_shell.py --port 39887 "mount"
python3 $SKILL/scripts/hdc_shell.py --host 192.168.1.20 "id"
python3 $SKILL/scripts/hdc_shell.py --stream "log -f"   # 需先 exit，Ctrl+C 无效
python3 $SKILL/scripts/hdc_shell.py --rc "test -f /x"; echo "rc=$?"

# 传文件（295 MB/s / 220 MB/s，1 GB 各 3~5 秒）
python3 $SKILL/scripts/hdc_put.py 本地 远端
python3 $SKILL/scripts/hdc_get.py 远端 本地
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

## 传文件（双向，走本机 TCP 回环，不是 hdc FILE 协议）

**别用 base64 分块了。** 本机在应用沙箱侧 listen 一个回环端口，让 shell 域用自带的
`netcat` 连过来：下行 `netcat 127.0.0.1 <port> > 目标`，上行 `netcat 127.0.0.1 <port> < 源`。
同一个 socket 打通两头，二进制安全、无膨胀。

```bash
# 推（本机 → 设备）
python3 $SKILL/scripts/hdc_put.py "/本地/大文件.bin" "/data/local/tmp/大文件.bin"
python3 $SKILL/scripts/hdc_put.py 源 目标 --mode 644          # 顺带 chmod

# 拉（设备 → 本机）
python3 $SKILL/scripts/hdc_get.py "/data/local/tmp/大文件.bin" "./大文件.bin"
```

| 方式 | 1 GB 耗时 | 吞吐 | 适用 |
|---|---|---|---|
| netcat 回环（默认） | **3.5 s**（PUT）/ **4.6 s**（GET） | 290 / 220 MB/s | 任意大小，含二进制 |
| base64 分块（`--base64`） | 约 109 分钟 | ≈150 KB/s | 仅当壳域没有 netcat |
| hdc FILE 协议 | 未实现 | — | 需要 hdc 二进制，本 skill 不用 |

要点：

- `hdc_put.py` 的校验是 `wc -c` 回读；`hdc_get.py` 先 `wc -c` 问大小再按**长度**收，
  不依赖 netcat 关闭连接（toybox 的 nc 读完文件不关 socket，靠 EOF 会永远挂住）。
- 拉取先写 `.part`，长度对上才 rename。
- 目标目录必须在 shell 域可写（U 盘 / `Download/` / `/data/local/tmp`）。

## 装 HAP（推包 → bm install → 清理，一条命令）

```bash
python3 $SKILL/scripts/hdc_install_hap.py /本地/app.hap
python3 $SKILL/scripts/hdc_install_hap.py app.hap --no-replace   # 首次装，不加 -r
python3 $SKILL/scripts/hdc_install_hap.py app.hap -w 300         # bm 等待上限（最小 180）
python3 $SKILL/scripts/hdc_install_hap.py app.hap --grant        # 装完直接授权限
python3 $SKILL/scripts/hdc_install_hap.py app.hap --keep         # 保留临时包排查
```

流程固定三步，退出码区分阶段：`0` 成功 / `1` 认证失败 / `2` 用法或本地文件问题 /
`3` 传输字节数不一致 / `4` bm 安装失败。

- 远端路径固定 `/data/local/tmp/hdc_<6位随机>.hap`：shell 域可写，bm 也读得到。
- **包必须已签名**。设备端不接受未签名包，bm 报 `code:9568320 error: no signature file.`
  签名要在 DevEco 或 `hap-sign-tool` 里做，本 skill 只负责传和装。
- bm 安装失败时进程退出码**仍可能是 0**，所以判定只看输出里有没有 `successfully`，
  失败原因原样透出 `code:` / `error:` 行。

## 参数（R1 起）

| 参数 | 作用 |
|---|---|
| `--host` | 连**局域网里的另一台**设备（默认 `127.0.0.1` 只连本机） |
| `--port` | 无线调试端口，默认 39887，也可用 `HDC_PORT` 环境变量 |
| `--ver` | daemon 版本串，默认 `Ver: 3.2.0f`，也可用 `HDC_VER` |
| `--name` | 公钥上报时的 hostname，默认 `hdcpy`；改了可能触发重新授权 |
| `--idle` | 命令静默超时秒数，默认 5（结束帧优先，正常不会等满） |
| `--stream` | 边收边打印到 stdout，长任务看进度用 |
| `--rc` | 把远端退出码作为本进程退出码（`( ... ); echo $?` 包裹，`exit` 也能拿到） |
| `-m` | 同一会话跑多条命令 |
| `-q` | 不打印 `$ cmd` 回显 |

**性能基准**（真机实测，同一会话）：

| 操作 | R0（靠 socket 空闲超时判定结束） | R1（结束帧驱动） |
|---|---|---|
| 单条命令 | 40 s | **0.41 s** |
| 4 条 `-m` | 133 s | **0.49 s** |

R0 每条命令都要空等满 `idle` 超时才返回，慢在两个地方：认证三轮各等一次超时，命令再等一次。
R1 收到 `cmd=2` 结束帧立即返回。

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
9. **认证成功后必须排空 socket 残留**。daemon 在 `AUTH_OK` 之后还会发收尾帧，不清掉的话
   第一条命令读到它当场「结束」，输出错位一格（表现为第 N 条命令打印第 N-1 条的结果）。
   脚本里用 `drain()` + `select(...,0)` 处理，`recv_frames` 的 `carry` 参数负责跨调用保留半帧。

## 复用注意

- **少发**：每次新连接都可能触发授权确认。批量操作用 `-m` 一次连完。R1 之后单命令约 0.4 s，
  串联 20 条也就 8 s，没必要为一两条命令反复开连接。
- 密钥在 `~/.harmony/hdckey`（私钥）+ `.pub`。缺失时先在 PC 上 `hdc keygen` 再推过来，本 skill 不生成密钥。
- `Hdc` 类可以直接 import 复用：`h.push_file(src, dst)` / `h.pull_file(src, dst)` 就是上面两个 CLI 的内核。

协议细节（帧格式、protobuf 字段、TLV 布局）见 `references/protocol.md`。
