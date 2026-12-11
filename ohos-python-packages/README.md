# ohos-python-packages

在 HarmonyOS / OpenHarmony 上安装带 C/C++ 扩展的 Python 三方库（numpy、pandas、scipy、matplotlib、scikit-learn、opencv、lxml、pillow、cryptography 等）。

## 三个硬约束

鸿蒙 Python 与通用 Linux **不是**二进制兼容的。装任何含原生扩展的包之前，先确认这三条：

| 约束 | 表现 | 后果 |
|---|---|---|
| 平台标签是 `ohos_aarch64`，不是 `linux_aarch64` | pip 只认 `cp312-cp312-ohos_aarch64` | PyPI 上的 manylinux / linux wheel **全部不匹配** |
| 系统无编译工具链 | 无 `gcc`/`cc`/`clang`/`make` | 一旦回落到 sdist 必然失败 |
| 所有 `.so` 必须鸿蒙签名 | 未签名的 `.so` 无法 dlopen | 装上了也 `import` 不了 |

纯 Python 包（`py3-none-any`）不受影响，直接从 PyPI 装。

### 一分钟探明环境

```python
from pip._internal.utils.compatibility_tags import get_supported
tags = [str(t) for t in get_supported()]
print([t for t in tags if "aarch64" in t or "ohos" in t][:6])
print("支持 manylinux:", any("manylinux" in t for t in tags))
```

`manylinux` 为 `False` 且出现 `ohos_aarch64` → 走下面这条路。

## 核心路线：社区鸿蒙源 + 禁止源码构建

社区维护了一个专供鸿蒙的 PyPI 源，托管**已编译且已签名**的 `ohos_aarch64` wheel：

```
https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/
```

它只托管**含原生扩展**的包，纯 Python 依赖仍在公共 PyPI。所以必须双源：

```bash
python3 -m pip install --only-binary=:all: \
  --index-url https://pypi.org/simple \
  --extra-index-url https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/ \
  numpy pandas scipy matplotlib
```

### `--only-binary=:all:` 是必须的，不是可选优化

pip 默认选最新版。某个包的最新版在 PyPI 上只有 sdist，pip 就会挑它转去源码编译，然后在 `cmake` / `make` / `meson` 处炸掉 —— 报错里根本看不出缺哪个包。

加上这个参数后，pip 会**跳过所有没有匹配 wheel 的版本**，回落到鸿蒙源里的可用版本。

### 先查某个包有没有鸿蒙 wheel

```python
import httpx, re
B = "https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/"
for p in ["numpy", "pandas", "scipy", "matplotlib", "scikit-learn"]:
    r = httpx.get(B + p + "/", timeout=40, follow_redirects=True)
    w = [n for n in re.findall(r'href="([^"]+\.whl)', r.text) if "ohos" in n]
    print(p, r.status_code, w[-1].split("/")[-1] if w else "无")
```

## 已知坑

### 1. numpy 能用，scipy 不能用

`numpy` 的 ohos wheel **静态链接** BLAS，直接可用。

`scipy` 的 wheel 把 BLAS 留成外部依赖，且 `DT_NEEDED` 里写的是**绝对路径**：

```
/storage/Users/currentUser/.local/lib/libopenblas.so
```

该文件不在源里、不在系统里，也不在任何其它 wheel 里（scikit-learn / opencv / scikit-image 都是静态链接）。结果是 scipy 14 个子模块里只有 `scipy`、`scipy.constants`、`scipy.io`、`scipy.sparse` 能导入，其余全部 `Error loading shared library`。

要真修好，需要一份 `aarch64-linux-ohos` 的 OpenBLAS：

- 必须在 Linux/macOS 宿主机上用 OHOS SDK 的 clang 交叉编译（`--target=aarch64-linux-ohos`，`NOFORTRAN=1`），设备上无工具链，编不出来
- 编好后放到 `/storage/Users/currentUser/.local/lib/libopenblas.so`

本机没有 `readelf` / `ldd`，用 `scripts/elf_deps.py` 查缺哪个动态库：

```bash
python3 scripts/elf_deps.py scipy/linalg/_fblas.cpython-312-aarch64-linux-ohos.so
```

### 2. matplotlib 的 wheel 漏了 mpl_toolkits

社区 wheel **不含 `mpl_toolkits/` 目录**（`RECORD` 里 0 条），3D 绘图表不可用，import 时有 `Unable to import Axes3D` 警告。

`mpl_toolkits` 是纯 Python，从**同版本** sdist 补即可：用 PyPI JSON API 取 `matplotlib==<已装版本>` 的 `.tar.gz`，解出 `*/lib/mpl_toolkits/` 到 `site-packages/mpl_toolkits/`。不要用 `pip download --no-binary`（可能触发构建）。

### 3. `/tmp` 只读

临时目录放工作区或 `$HOME` 下，不要放 `/tmp`。

### 4. `rm` 不可用

见 [ohos-file-delete](../ohos-file-delete/)。

## 验证：必须跑真实计算

`.so` 存在 ≠ 能加载。装完一定要 import 并做一次真实运算：

```python
import numpy as np, pandas as pd
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
print("numpy", np.__version__, (np.arange(12.).reshape(3,4) @ np.arange(12.).reshape(3,4).T).sum())
print("pandas", pd.__version__, pd.DataFrame({"a":[1,2],"b":[3,4]}).sum().to_dict())
fig, ax = plt.subplots(); ax.plot([1,2,3],[1,4,9]); fig.savefig("ok.png")
print("matplotlib", matplotlib.__version__, "渲染成功")
```

`scripts/verify.py` 会逐库体检并输出 markdown 报告。

## 速查

| 项 | 值 |
|---|---|
| 鸿蒙 wheel 源 | `https://artifacts-cn-beijing.volces.com/repository/ophcd.pypi/simple/` |
| 平台标签 | `cp312-cp312-ohos_aarch64`（随 Python 版本变） |
| 必带参数 | `--only-binary=:all:` + 双源 |
| 用户级安装位置 | `/storage/Users/currentUser/.local/lib/python3.12/site-packages` |
| 外部 BLAS 预期位置 | `/storage/Users/currentUser/.local/lib/libopenblas.so`（**默认不存在**） |
| 临时目录 | 不要用 `/tmp` |

## 文件

```
scripts/verify.py    逐库体检：真实运算验证 .so 能加载，输出 markdown 报告
scripts/elf_deps.py  纯 Python 解析 ELF 的 DT_NEEDED / RPATH / SONAME
```

## License

[MIT](../LICENSE)
