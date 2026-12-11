# 坑与处置（OpenHarmony / HarmonyOS aarch64）

## 1. onnxruntime 装不上、装上加载失败

**PyPI 的 `onnxruntime` wheel 在本机不可用**：`.so` 硬编码 `/storage/Users/currentUser/.local/lib/libopenblas.so`（不存在），且签名后仍缺 glibc 依赖。不要走 pip 路线。

**唯一可行路径**：npm 包 `@ohos-ports/onnxruntime-node`（musl aarch64 原生 ORT 1.21），拷进工作目录即可 `require`。

```
npm install @ohos-ports/onnxruntime-node
```

## 2. 原生 .so 报 `EACCES` / rc=126

鸿蒙要求原生 ELF 带代码签名，未签名一律拒绝执行。若出现该错误：

- 优先直接复用已签名好的缓存（`setup.sh` 会自动找）
- 需要重签时用 `/data/storage/el1/bundle/libs/arm64/binary-sign-tool sign ... -selfSign 1`，自签名即可
- glibc 动态二进制在鸿蒙上会 segfault，必须用 **musl 静态** 或官方 ohos-port

## 3. `rm` 报 `bad interpreter: /bin/bash: No such file or directory`

WorkBuddy 的 safe-delete shim 在部分命令里失效。**删文件统一用 Python**：

```
python3 -c "import os; os.remove('/path/file')"
# 删目录
python3 -c "import shutil; shutil.rmtree('/path/dir', ignore_errors=True)"
```

## 4. 任务莫名中断，日志只有一行 `start`

内存不足被 OOM 杀掉（不产生 stderr）。`sr_x4.js` 每帧分配约 78 MB 张量。

处置：
- 跑前看 `MemAvailable`，低于 1.5 GB 别跑 4x
- 改用 ESPCN 2x（内存 < 200 MB）
- 分片调小（`shardFrames: 200`），中断只损失半片 ≈ 20 分钟
- 别在跑大任务时同时开其他应用

## 5. 分片续跑

`sr_x4.js` 每完成一片写 `s_NNN.mp4.done`。重启时从最后一个 `.done` 之后继续。

注意：
- **未完成的那一片会被删除重跑**（文件里没有 `.done` 就视为废片），所以片越小损失越小
- 中途改 `shardFrames` 会造成帧错位（片边界变了），只能从头
- 只有帧数严格一致的 `s_*.mp4` 才能用 concat 拼接，别手工混入别的编码参数

## 6. 色彩偏移 / 发灰 / 对比度变化

- ESPCN 管线（`sr_y2x.js`）：全程 `yuv420p` 直通，只推理 Y 平面，UV 双线性放大，**无 RGB 转换，无色偏**
- Real-ESRGAN 管线（`sr_x4.js`）：模型要求 RGB，必须 `format=rgb24` 解码再编码回 `yuv420p`；已显式写 `bt709` 色彩标签，否则播放器按 bt601 解释会偏色
- 编码端统一加 `-colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv`

## 7. 成品没有声音

超分管线只输出视频轨。`sr_y2x.js` 会自动从原片 `-map 1:a:0?` 回填音轨；`sr_x4.js` 的分片拼接必须用 `join.sh`，它负责 concat + 回填音频。别用 `-c copy` 手工拼，容易丢音轨。

## 8. 速度突然掉到 1/5

大概率是 ffmpeg 没降优先级在抢核。确认所有 ffmpeg 调用都套了 `nice -n 15`。用 `cat /proc/loadavg` 和按进程统计的 CPU tick 判断，不要相信 load 平均值（鸿蒙上 D 状态进程会把 load 顶得很高但不吃 CPU）。

## 9. ffprobe 拿不到 nb_frames

部分 mp4 无该字段，用 `duration × fps` 估算；分片统计帧数用 `-count_packets -show_entries stream=nb_read_packets`。
