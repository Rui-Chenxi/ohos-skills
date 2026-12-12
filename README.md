# ohos-skills

HarmonyOS / OpenHarmony **aarch64 设备上实打实用过**的一组 Skill，解决的是"设备上没有 root、没有编译工具链、exec 受限"这类真实限制下的具体问题。

所有代码都不是在 PC 上写完拷过来的，而是在设备本机（HarmonyOS 7 / aarch64 / Python 3.12 / Node 24）上跑通、踩坑、改到能用之后固化的。文中的数字都是实测值，不是估算。

## 包含什么

| Skill | 一句话 | 解决的核心限制 |
|---|---|---|
| [hdc-wireless-debug](hdc-wireless-debug/) | 设备本机用纯 Python 直连自己的 hdc 无线调试端口，拿到 shell 域；含双向传文件、一键装 HAP | 应用沙箱写不了外接 U 盘、读不到挂载信息、exec 受限 |
| [ohos-video-superres](ohos-video-superres/) | 本地 ONNX 推理做视频超分（ESPCN 2x / Real-ESRGAN 4x） | CLI ffmpeg 被 EPERM 挡住，改走进程内 FFmpeg 7 |
| [ohos-file-delete](ohos-file-delete/) | 绕开坏掉的 `rm` shim，可靠删除文件与目录 | `rm` 内部调 `/bin/bash`，而该路径不存在 |
| [ohos-python-packages](ohos-python-packages/) | 在鸿蒙上装带 C 扩展的 Python 包 | wheel 平台标签是 `ohos_aarch64`，PyPI 的 manylinux 全部不匹配 |

四个 Skill 出自同一台设备、同一段折腾，彼此有交叉引用（比如写 U 盘要用 hdc，装包失败要换 shell 域排查）。

## 环境前提

这些 Skill 面向的是**受限的鸿蒙设备端环境**，典型特征：

- 系统：HarmonyOS 7 / OpenHarmony aarch64
- 无 root、无 `sudo`/`su`
- 无 C/C++ 工具链（`gcc`/`clang`/`make`/`cmake` 全无）
- `exec` 只允许系统白名单和 app bundle 内路径，`/storage` 下的 ELF 一律 `EPERM`
- Python 在 app bundle 内（`python3.12`），Node 同样
- `/tmp` 只读，`rm` 是坏掉的 shim

**不是这个环境的机器上，部分内容仍然适用**（比如 hdc 协议逆向、ONNX 超分管线参数、Python wheel 标签排查），但权限相关的段落可能不成立。

## 测试设备

全部代码在一台机器上跑通后固化，数字为实测值：

| 项 | 值 |
|---|---|
| 型号 | `QXS-W00` |
| 系统 | HarmonyOS `7.0.0.130(SP8C00E130R6P5)` |
| API / ABI | 26 / `arm64-v8a` |
| hdc daemon | `Ver: 3.2.0f`，无线调试端口 `39887` |
| shell 域 | `uid=2000(shell)`，组含 `file_manager(1006)` |
| 运行时 | Python 3.12.9（app bundle 内）、Node v24.13.0 |

未验证：HarmonyOS 6.x 及更早、x86_64 鸿蒙、`AUTH_ENCRYPT`（TLS-PSK）模式。

## 安装

Skill 是给 Agent 用的目录约定：一个目录 + `SKILL.md`（含 frontmatter `name` / `description`）+ 可选 `scripts/`。

```bash
# WorkBuddy 用户级 skill 目录
cp -r hdc-wireless-debug ~/.workbuddy/skills/
cp -r ohos-file-delete  ~/.workbuddy/skills/
```

`SKILL.md` 正文里的路径示例写的是作者机器上的绝对路径（`/storage/Users/currentUser/...`），**在你机器上要换成自己的**。脚本本身多数不依赖这些路径，靠命令行参数传入。

## 为什么值得看

如果你也在鸿蒙设备上做实际工作，这几个坑大概率会撞上：

1. `rm` 删不掉文件，还返回 exit 0 —— 见 [ohos-file-delete](ohos-file-delete/)
2. `pip install numpy` 报 "No matching distribution found" —— 见 [ohos-python-packages](ohos-python-packages/)
3. 往 U 盘写文件 `EPERM`，明明权限位看起来没问题 —— 见 [hdc-wireless-debug](hdc-wireless-debug/)
4. 自编译的 ffmpeg 昨天能跑今天 `EPERM` —— 见 [ohos-video-superres](ohos-video-superres/)

每条都写了排查过程、判定依据和最终结论，包括几条**排除掉的错误猜想**（比如"证书过期""OTA 覆盖"），省得你重新走一遍。

## 相关项目

| 项目 | 关系 |
|---|---|
| [EriDeLee/harmony-hdc](https://github.com/EriDeLee/harmony-hdc) | 同样"手机本机连 hdcd"的另一个实现，用 ArkTS 写成可安装的 App。优势集中在**交互式终端**（Ctrl+C、控制码解析、80 列重画）和**真 FILE 通道**，另带 GUI、电源控制、内置 AGENT。本项目在传文件吞吐（291 MB/s 对 32 KB/帧滑窗）、可编程性、零安装上更强，两边都支持连局域网对端设备。想**人手操作**选它；想**脚本/Agent 调用**选本仓库 |
| [openharmonyinsight/openharmony-skills](https://github.com/openharmonyinsight/openharmony-skills) | OpenHarmony 官方 98 个 Skill，全部面向源码开发（构建、PR 流程、UT 生成、代码评审、XTS），没有一个涉及设备运行时权限。两者零重叠，可同时安装 |
| [Tlntin/GetHdcDevices](https://github.com/Tlntin/GetHdcDevices) | Windows 桌面端发现并无线连接鸿蒙设备，解决的是 PC 侧的问题 |

**本仓库的定位**：设备端、无 UI、可被脚本和 AI Agent 直接调用的能力层。不追求功能最全，追求"一条命令就能嵌进自动化流程"。全部 MIT，可自由拷贝修改。

## 已知不足

- `hdc-wireless-debug` 的 shell 是单命令/多命令模式，**不是交互式终端**（无 Ctrl+C、无终端控制码解析）；`--stream` 只能实时打印输出，不能回传按键
- `hdc-wireless-debug` 传文件走本机 TCP 回环 + shell 域 `netcat`，不是 hdc 的 FILE 协议——速度够（1 GB 3.5 s）但要求壳域有 `netcat`，没有时回退 base64 分块（很慢）
- `hdc-wireless-debug` 在设备要求 `AUTH_ENCRYPT`（TLS-PSK 加密信道）时直接失败，未实现该模式
- `hdc-wireless-debug` 的 `hdc_install_hap.py` 只负责推包与调用 `bm install`，**不含签名**：未签名包会被设备拒绝（`code:9568320 error: no signature file`），需先在 DevEco 或 `hap-sign-tool` 里签好
- `ohos-video-superres` 的 4x 管线 0.11 fps，长片要挂机过夜；4x 模型约 4.7 MB，未随仓库分发，见该目录下 `assets/models/README.md`
- 所有内容针对 aarch64，x86_64 鸿蒙未验证

## License

[MIT](LICENSE)
