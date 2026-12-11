---
name: ohos-python-packages
description: >-
  在 HarmonyOS / OpenHarmony（鸿蒙 PC、鸿蒙开发板、鸿蒙沙箱）上安装带 C/C++ 扩展的
  Python 三方库（numpy、pandas、scipy、matplotlib、scikit-learn、opencv、lxml、pillow、
  cryptography 等）。当 pip install 报 "No matching distribution found"、
  "Failed building wheel"、"Could not find a make program"、"Error loading shared
  library"、"not a supported wheel on this platform"，或 .so 加载失败 / 签名校验失败时使用。
  核心是：识别平台的 ohos_aarch64 标签、改用社区鸿蒙 wheel 源、用 --only-binary 绕过源码编译。
  仅适用于鸿蒙（process.platform 为 ohos / openharmony 或 sys.platform == "ohos"）。
agent_created: true
---

# 鸿蒙上的 Python 三方库安装

## 先认清平台的三个硬约束

鸿蒙 Python 与通用 Linux **不是**二进制兼容的。装任何含 C 扩展的包前，先确认这三点：

| 约束 | 表现 | 后果 |
| --- | --- | --- |
| 平台标签是 `ohos_aarch64`，不是 `linux_aarch64` | pip 只认 `cp312-cp312-ohos_aarch64` | PyPI 上的 manylinux/linux wheel **全部不匹配** |
| 系统无编译工具链 | 无 `gcc`/`cc`/`clang`/`make` | 一旦回落到源码包（sdist）必然失败 |
| 所有 `.so` 必须鸿蒙签名 | 未签名的 `.so` 无法 dlopen | 装上了也 `import` 不了 |

**纯 Python 包不受影响**（`py3-none-any` wheel 可直接从 PyPI 装）。只有含原生扩展的包才需要鸿蒙专属 wheel。

### 一分钟探明环境

```bash
python3 - <<'EOF'
from pip._internal.utils.compatibility_tags import get_supported
tags=[str(t) for t in get_supported()]
print("平台标签样例:", [t for t in tags if 'aarch64' in t or 'ohos' in t][:6])
print("是否支持 manylinux:", any('manylinux' in t for t in tags))
EOF
```

只要 `manylinux` 为 False、且出现 `ohos_aarch64`，就走下面的路线。

## 核心路线：社区鸿蒙 wheel 源 + 禁止源码构建

社区维护了一个专供鸿蒙的 PyPI 源，托管**已编译且已签名**的 `ohos_aarch64` wheel：

```
https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/
```

它只托管**含原生扩展**的包；纯 Python 依赖仍在公共 PyPI。因此必须用
`--index-url`（PyPI）+ `--extra-index-url`（鸿蒙源）**双源**，否则纯 Python 依赖装不上。

### 关键陷阱：必须加 `--only-binary=:all:`

pip 默认选最新版。某个包的**最新版在 PyPI 上只有 sdist**，pip 就会挑它并转去源码编译，
然后在 `cmake` / `make` / `meson` 环节炸掉，报错里根本看不到缺哪个包。

**加 `--only-binary=:all:` 后，pip 会跳过所有没有匹配 wheel 的版本，回落到鸿蒙源里的可用版本。**

```bash
python3 -m pip install --only-binary=:all: \
  --index-url https://pypi.org/simple \
  --extra-index-url https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/ \
  numpy pandas scipy matplotlib
```

### 先探查某个包有没有鸿蒙 wheel

```bash
python3 - <<'EOF'
import httpx, re
B="https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/"
for p in ["numpy","pandas","scipy","matplotlib","scikit-learn","opencv-python-headless"]:
    r=httpx.get(B+p+"/",timeout=40,follow_redirects=True)
    w=[n for n in re.findall(r'href="([^"]+\.whl)',r.text) if "ohos" in n]
    print(p, r.status_code, w[-1].split("/")[-1] if w else "无")
EOF
```

列举源里托管的**全部**包（不要用 `.*` 猜，列表页格式是 `<a href="名称/">`）：

```bash
python3 -c "
import httpx,re
r=httpx.get('https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/',timeout=60)
print(sorted(set(re.findall(r'href=\"([^\"/]+)/\"', r.text))))
"
```

## 已知坑与对策

### 1. numpy 能用，scipy 不能用（缺 libopenblas.so）

`numpy` 的 ohos wheel **静态链接** BLAS，直接可用。
`scipy` 的 ohos wheel 把 BLAS 留成**外部依赖**，且 `DT_NEEDED` 里是**绝对路径**：

```
/storage/Users/currentUser/.local/lib/libopenblas.so
```

该文件不在源里、不在系统里、也不在任何其他 wheel 里（scikit-learn / opencv / scikit-image
都是静态链接）。**装上 scipy 后 14 个子模块里只有 4 个能导入**
（`scipy`、`scipy.constants`、`scipy.io`、`scipy.sparse`），其余全部 `Error loading shared library`。

自查缺哪个动态库（本机没有 `readelf`/`ldd`，用自带的纯 Python ELF 解析器）：

```bash
python3 elf_deps.py scipy/linalg/_fblas.cpython-312-aarch64-linux-ohos.so
```

**要真正修好 scipy**，需要一份 aarch64-linux-ohos 的 OpenBLAS：

- 必须在 **Linux/macOS 宿主机**上用 OHOS SDK 的 clang 交叉编译
  （`--target=aarch64-linux-ohos`，`NOFORTRAN=1`），设备上无工具链、编不出来；
- 编好后放到 `/storage/Users/currentUser/.local/lib/libopenblas.so`；
- 或改用 Harmonybrew 生态（`brew install ohos-sdk` 等），但这属于**系统级改动**，须先取得用户同意。

### 2. matplotlib 的 wheel 漏了 mpl_toolkits

社区 matplotlib wheel **不含 `mpl_toolkits/` 目录**（`RECORD` 里 0 条），
导致 3D 绘图表不可用，且 import 时会有 `Unable to import Axes3D` 警告。

`mpl_toolkits` 是**纯 Python**，可从**同版本**源码包补齐（无编译、无风险）：

用 PyPI JSON API 取 `matplotlib==<已装版本>` 的 `.tar.gz`，
解包 `*/lib/mpl_toolkits/` 全部文件到 `site-packages/mpl_toolkits/`。
不要用 `pip download --no-binary`（可能触发构建），直接按 URL 下载 tarball 更稳。

### 3. `/tmp` 是只读文件系统

下载/解压的临时目录**不要放 `/tmp`**，改用工作区或 `$HOME` 下的目录。

### 4. `rm` 在本机不可用

PATH 里的 `rm` 是 shim，内部调 `/bin/bash`（不存在），必然失败且**退出码不一定非 0**。
改用 Node（会进回收站，可恢复）并回读校验：

```bash
node -e 'const fs=require("fs");const p="/abs/path";
fs.rmSync(p,{recursive:true,force:true});
console.log(fs.existsSync(p)?"✗ 仍存在":"✓ 已删除");'
```

详见 `ohos-file-delete` 技能。

## 验证：必须跑真实计算，不能只看装上了

`.so` 存在 ≠ 能加载。装完一定要 import 并做一次真实运算：

```bash
python3 - <<'EOF'
import numpy as np, pandas as pd
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
print("numpy", np.__version__, (np.arange(12.).reshape(3,4) @ np.arange(12.).reshape(3,4).T).sum())
print("pandas", pd.__version__, pd.DataFrame({"a":[1,2],"b":[3,4]}).sum().to_dict())
fig, ax = plt.subplots(); ax.plot([1,2,3],[1,4,9]); fig.savefig("ok.png")
print("matplotlib", matplotlib.__version__, "渲染成功")
EOF
```

## 配套脚本（本技能 `scripts/` 目录）

- `scripts/verify.py` —— 逐库体检：跑真实运算验证 `.so` 能加载，并输出 markdown 报告。
- `scripts/elf_deps.py` —— 本机无 `readelf`/`ldd` 时，用纯 Python 解析 ELF 的
  `DT_NEEDED` / `RPATH` / `SONAME`，用来定位「缺哪个 `.so`」。

```bash
/data/storage/el1/bundle/libs/arm64/python/bin/python3 <本技能目录>/scripts/elf_deps.py <某个 .so 路径>
python3 <本技能目录>/scripts/verify.py
```

## 速查表

| 项 | 值 |
| --- | --- |
| 鸿蒙 wheel 源 | `https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/` |
| 平台标签 | `cp312-cp312-ohos_aarch64`（随 Python 版本变） |
| 安装必带参数 | `--only-binary=:all:` + 双源（`--index-url` PyPI + `--extra-index-url` 鸿蒙源） |
| 用户级安装位置 | `/storage/Users/currentUser/.local/lib/python3.12/site-packages` |
| 外部 BLAS 预期位置 | `/storage/Users/currentUser/.local/lib/libopenblas.so`（**默认不存在**） |
| 临时目录 | 不要用 `/tmp`（只读） |
| 删除文件 | 用 Node `fs.rmSync`，不用 `rm` |

## 排查系统侧信息：换 shell 域

`.so` 加载失败、怀疑系统库缺失、要看 daemon/挂载/设备节点等应用域看不到的东西时，
用 `hdc-wireless-debug` skill 以 `uid=2000(shell)` 执行命令，能多看一层：

```bash
HDC=/storage/Users/currentUser/.workbuddy/skills/hdc-wireless-debug
python3 $HDC/scripts/hdc_shell.py -m \
  "param get const.product.software.version" \
  "ls -l /storage/Users/currentUser/.local/lib/" \
  "mount | grep -i storage"
```

边界：shell 域**没有 root**，`/dev/block`、`/proc/partitions` 仍被 SELinux 拒绝；
它解决的是「应用沙箱权限位不够」，不是「系统级不可见」。
