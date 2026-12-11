"""Scientific Python stack health check for HarmonyOS / OpenHarmony aarch64.

Checks more than importability: it exercises the native extensions (.so built
for aarch64-linux-ohos) to confirm the HarmonyOS signature check passes and the
libraries actually dlopen and compute.

Run:
    python3 verify.py
Writes a markdown report next to this file.
"""

import os
import sys
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
results = []


def check(name, fn):
    try:
        results.append((name, "PASS", fn()))
    except Exception as exc:
        results.append((name, "FAIL", f"{type(exc).__name__}: {exc}"))
        print(f"  [traceback] {name}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)


def check_numpy():
    import numpy as np

    a = np.arange(12, dtype=float).reshape(3, 4)
    return (
        f"v{np.__version__} | a @ a.T 迹 {float(np.trace(a @ a.T).__float64__()):.0f}"
        if hasattr(np.trace(a @ a.T), "__float64__")
        else f"v{np.__version__} | a @ a.T 迹 {float(np.trace(a @ a.T)):.0f} | "
        f"svd 奇异值 {np.linalg.svd(a, compute_uv=False).round(3).tolist()}"
    )


def check_scipy():
    """scipy needs an external libopenblas.so; report how much actually works."""
    import importlib

    mods = [
        "scipy", "scipy.constants", "scipy.io", "scipy.sparse", "scipy.special",
        "scipy.fft", "scipy.ndimage", "scipy.spatial", "scipy.optimize",
        "scipy.interpolate", "scipy.stats", "scipy.signal", "scipy.linalg",
        "scipy.integrate",
    ]
    ok, bad = [], []
    for m in mods:
        try:
            importlib.import_module(m)
            ok.append(m)
        except Exception as exc:
            bad.append((m, f"{type(exc).__name__}: {str(exc).splitlines()[0]}"))

    if bad:
        raise RuntimeError(
            f"{len(bad)}/{len(mods)} 个子模块不可用（缺 libopenblas.so）；"
            f"可用: {', '.join(ok)}"
        )
    return f"{len(ok)}/{len(mods)} 子模块全部可用"


def check_pandas():
    import pandas as pd

    df = pd.DataFrame({"g": ["a", "a", "b", "b"], "v": [1.0, 3.0, 2.0, 6.0]})
    agg = df.groupby("g")["v"].mean().round(2).to_dict()
    return f"v{pd.__version__} | groupby 均值 {agg} | 透视可用 {df.pivot_table is not None}"


def check_matplotlib_2d():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    x = np.linspace(0, 2 * np.pi, 400)
    fig, ax = plt.subplots(figsize=(6, 3.2), dpi=140)
    ax.plot(x, np.sin(x), color="#534AB7", linewidth=2, label="sin(x)")
    ax.plot(x, np.cos(x), color="#1D9E75", linewidth=2, label="cos(x)")
    ax.set_title("matplotlib 2D native rendering")
    ax.set_xlabel("x (rad)")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    out = os.path.join(HERE, "matplotlib_2d.png")
    fig.savefig(out)
    plt.close(fig)
    return f"v{matplotlib.__version__} | Agg 后端 | {os.path.basename(out)} {os.path.getsize(out)} bytes"


def check_matplotlib_3d():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from mpl_toolkits.mplot3d import Axes3D  # noqa: F401

    x = np.linspace(-5, 5, 60)
    X, Y = np.meshgrid(x, x)
    Z = np.sin(np.sqrt(X ** 2 + Y ** 2))
    fig = plt.figure(figsize=(5, 4), dpi=140)
    ax = fig.add_subplot(111, projection="3d")
    ax.plot_surface(X, Y, Z, cmap="viridis", linewidth=0)
    ax.set_title("3D surface check")
    fig.tight_layout()
    out = os.path.join(HERE, "matplotlib_3d.png")
    fig.savefig(out)
    plt.close(fig)
    return f"mpl_toolkits.mplot3d 可用 | {os.path.basename(out)} {os.path.getsize(out)} bytes"


def check_native_ext():
    import glob
    import importlib.util

    parts = []
    for mod in ("numpy", "scipy", "pandas", "matplotlib", "contourpy", "kiwisolver"):
        spec = importlib.util.find_spec(mod)
        if not spec or not spec.submodule_search_locations:
            continue
        pkg = list(spec.submodule_search_locations)[0]
        n = len(glob.glob(os.path.join(pkg, "**", "*.so"), recursive=True))
        parts.append(f"{mod} {n}")
    return "已安装原生扩展: " + " / ".join(parts)


check("numpy", check_numpy)
check("scipy", check_scipy)
check("pandas", check_pandas)
check("matplotlib 2D", check_matplotlib_2d)
check("matplotlib 3D", check_matplotlib_3d)
check("native extensions", check_native_ext)

lines = []
lines.append("# 科学计算栈体检报告")
lines.append("")
lines.append(f"- 检查时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
lines.append(f"- 解释器：`{sys.executable}`")
lines.append(f"- Python {sys.version.split()[0]} / 平台 `{sys.platform}`")
lines.append("")
lines.append("| 组件 | 结果 | 明细 |")
lines.append("| --- | --- | --- |")
for name, status, detail in results:
    mark = "通过" if status == "PASS" else "**失败**"
    lines.append(f"| {name} | {mark} | {detail} |")
lines.append("")

passed = sum(1 for _, s, _ in results if s == "PASS")
lines.append(f"**汇总：{passed}/{len(results)} 项通过。**")
lines.append("")

report = "\n".join(lines)
with open(os.path.join(HERE, "环境体检报告.md"), "w", encoding="utf-8") as fh:
    fh.write(report)

print("=" * 68)
for name, status, detail in results:
    print(f"[{status:4}] {name:17} {detail[:96]}")
print("=" * 68)
print(f"汇总: {passed}/{len(results)} 项通过")
