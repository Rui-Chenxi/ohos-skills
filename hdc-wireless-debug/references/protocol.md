# hdc 协议细节（HarmonyOS 7 / daemon 3.2.0f 实测）

来源：`developtools_hdc`（OpenHarmony master）`src/common/{channel.h,session.h,serial_struct.h,define.h}` + 真机抓包校验。

## 1. 传输层

TCP 到 `127.0.0.1:<port>`。**先发后收，客户端不需要读 108 字节 ChannelHandShake**。

> 反例警告：`w1663/hdc-js` 那套「服务端先发 108 字节握手、客户端回同样 108 字节」在 HarmonyOS 7 真机上不成立——发了就会被断连。真机只认下面的 PayloadHead 帧。

## 2. 帧格式（PayloadHead，11 字节头）

```
offset  size  field
0       2     "HW"                      magic
2       2     0x0000                    reserve
4       1     0x01                      protoVer
5       2     headSize (u16 BE)         protobuf 长度
7       4     dataSize (u32 BE)         载荷长度
11      H     protobuf PayloadProtect
11+H    D     payload
```

`PayloadProtect` 字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| 1 | varint | channelId（shell 会话用 0） |
| 2 | varint | commandFlag |
| 3 | varint | checkSum（填 0，不校验） |
| 4 | varint | vCode，固定 `0x09` |

## 3. 命令号

| cmd | 名称 |
|---|---|
| 1 | CMD_HANDSHAKE（也是认证协商） |
| 5 | CMD_TARGET_LIST |
| 11 | CMD_CHECK_SERVER |
| 10 | 输出回流（daemon → 客户端） |
| 9 | 错误回流 |
| 1001 | CMD_UNITY_EXECUTE（shell 单次执行，payload 为命令行 + `\n`） |
| 2000 / 2001 | SHELL_INIT / SHELL_DATA（交互式，本 skill 未用） |

## 4. 认证（SessionHandShake 载荷）

protobuf 字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| 1 | bytes | banner `"OHOS HDC"` |
| 2 | varint | authType |
| 3 | varint | sessionId（**每次连接必须不同**） |
| 4 | bytes | buffer 1（错误消息回流） |
| 5 | bytes | buffer 2（token / 签名 / 公钥） |
| 6 | bytes | version |

authType 枚举：

```
0 AUTH_NONE  1 AUTH_TOKEN  2 AUTH_SIGNATURE  3 AUTH_PUBLICKEY
4 AUTH_OK    5 AUTH_FAIL   6 AUTH_SSL_TLS_PSK
```

### 三轮流程

```
C → auth=0, buf1 = TLV(supportfeatures, "Ver: 3.2.0f,tcp,ohos") + TLV(authtype, "1")
S → auth=3                                    (daemon 会话内生成随机 token)

C → auth=3, buf1 = hostname + 0x0c + PEM      (PEM 恰 625 字节)
S → auth=2, buf1 = token                      命中 /data/service/el1/public/hdc/hdc_keys
  ↳ 未命中 → 设备侧弹窗，用户点「始终信任」后写入白名单，下次不再弹

C → auth=2, buf1 = base64(sig)
     sig = RSA-PSS(SHA512, key=~/.harmony/hdckey)(token)
     openssl dgst -sha512 \
       -sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:digest \
       -sign ~/.harmony/hdckey <tokenfile>
S → auth=4                                    AUTH_OK
```

### TLV 布局

tag 与长度字段**都是 16 字节定宽**、空格（0x20）右填充：

```
"supportfeatures " (tag, 16B) | "33              " (len, 16B) | "<value>"
```

## 5. 错误码对照

| 错误 | 根因 |
|---|---|
| `E000001 版本太低` | 版本串缺 `Ver: ` 前缀，或与 daemon 不一致 |
| `E000002 公钥未设置` | PEM 长度不对（≠625）或 buf 缺 `hostname + 0x0c` 前缀 |
| `E000010 Auth failed` | 签名算法不对（必须 PSS+SHA512，saltlen=digest） |
| 收不到任何响应 | sessionId 重复，daemon 已断连 |
| `not support conn validation` | 首轮漏了 `supportfeatures` 特性 TLV |

## 6. shell 域的 SELinux 面

拿到 `u:r:sh:s0` 后，**比应用域宽但远非 root**：

- 可写：`/storage/External/<id>`（组 `file_manager` 1006）、`/storage/media/100/local/files/Docs`、`Download/`
- 可读：`/data/service` 部分、`/storage/media/...`
- 拒绝：`/proc/partitions`、`/dev/block`、`/mnt/share`、`/mnt/user`（SELinux 标签不允许，`ls` 报 Permission denied，不是权限位）
- 无 `sudo` / `su` / root 域
