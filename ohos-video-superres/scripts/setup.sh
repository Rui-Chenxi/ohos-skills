#!/bin/sh
# 准备视频超分工作区：模型 + onnxruntime 原生组件 + 路径自检
# 用法: sh setup.sh [工作目录]   默认 ./sr_work
set -e

SKILL_DIR=$(cd "$(dirname "$0")/.." && pwd)
WORK=${1:-"$PWD/sr_work"}
mkdir -p "$WORK/models" "$WORK/logs"

echo "== 工作区: $WORK"

# --- 1. ffmpeg ---
FFMPEG=""
for c in /storage/Users/currentUser/bin/ffmpeg "$(command -v ffmpeg 2>/dev/null)"; do
  [ -x "$c" ] && { FFMPEG="$c"; break; }
done
[ -n "$FFMPEG" ] || { echo "ERROR: 未找到 ffmpeg（需要 libx264 支持）"; exit 1; }
"$FFMPEG" -hide_banner -encoders 2>/dev/null | grep -q libx264 || { echo "WARN: ffmpeg 无 libx264，编码会失败"; }
echo "  ffmpeg: $FFMPEG"

NODE=$(command -v node)
[ -n "$NODE" ] || { echo "ERROR: 未找到 node"; exit 1; }
echo "  node: $NODE $($NODE -v)"

# --- 2. 模型 ---
for m in espcn-x2.onnx realesr-general-x4v3.onnx; do
  [ -s "$WORK/models/$m" ] || cp "$SKILL_DIR/assets/models/$m" "$WORK/models/$m"
done
echo "  模型: $(ls "$WORK/models" | tr '\n' ' ')"

# --- 2b. 把运行脚本复制进工作区（node 只在脚本所在目录向上找 node_modules）---
cp "$SKILL_DIR"/scripts/sr_y2x.js "$SKILL_DIR"/scripts/sr_x4.js "$WORK/"
echo "  脚本: sr_y2x.js sr_x4.js"

# --- 3. onnxruntime 原生组件 ---
ORT="$WORK/node_modules/@ohos-ports/onnxruntime-node"
if [ -f "$ORT/package.json" ]; then
  echo "  ORT: 已存在，跳过"
else
  REUSED=""
  for cand in \
    "$SR_ORT_CACHE" \
    /storage/Users/currentUser/WorkBuddy/*/work/sr/node_modules \
    /storage/Users/currentUser/.workbuddy/skills/ohos-video-superres/node_modules
  do
    [ -n "$cand" ] || continue
    for d in $cand; do
      if [ -f "$d/@ohos-ports/onnxruntime-node/package.json" ]; then
        # 必须整体复制：onnxruntime-node 依赖 onnxruntime-common 等 20+ 个包
        mkdir -p "$WORK/node_modules"
        cp -R "$d"/. "$WORK/node_modules/" 2>/dev/null || cp -R "$d"/* "$WORK/node_modules/" 2>/dev/null
        REUSED="$d"; break
      fi
    done
    [ -n "$REUSED" ] && break
  done
  if [ -n "$REUSED" ]; then
    echo "  ORT: 从本地缓存复用 -> $REUSED"
  else
    echo "  ORT: 本地无缓存，走 npm 安装（需要网络）"
    cd "$WORK"
    printf '{"name":"sr-work","private":true}\n' > package.json
    npm install --prefix "$WORK" @ohos-ports/onnxruntime-node || {
      echo "ERROR: npm 安装失败。检查 registry：npm config get registry"; exit 1; }
  fi
fi

# --- 4. 加载自检 ---
cd "$WORK"
$NODE -e "const o=require('@ohos-ports/onnxruntime-node');console.log('  ORT 加载成功')" 2>&1 | tail -6 || true
if ! $NODE -e "require('@ohos-ports/onnxruntime-node')" >/dev/null 2>&1; then
  echo "ERROR: onnxruntime-node 无法加载。见 references/troubleshooting.md 第 1/2 条"; exit 1
fi

# --- 5. 内存提示（4x 管线很吃内存）---
python3 - <<'PY'
import os
s = os.statvfs('/storage/Users/currentUser')
avail = s.f_bavail * s.f_frsize / 1048576
print('  磁盘可用: %.0f MB' % avail)
try:
    m = dict(l.split(':', 1) for l in open('/proc/meminfo').read().splitlines())
    free = int(m['MemAvailable'].split()[0]) // 1024
    print('  内存可用: %d MB' % free)
    if free < 1500:
        print('  WARN: 内存低于 1.5 GB，Real-ESRGAN 4x 很可能被 OOM 杀掉 —— 改用 2x ESPCN 或先释放内存')
except Exception:
    pass
PY

echo "== 完成。工作区: $WORK"
