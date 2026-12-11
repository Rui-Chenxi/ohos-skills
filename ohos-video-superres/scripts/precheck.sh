#!/bin/sh
# 管线选择器：开跑前先体检，告诉你现在能跑哪条管线、该跑哪条。
#
# 用法: sh precheck.sh [视频路径]
#
# 输出：环境体检表 + 片源参数 + 推荐管线 + 可直接复制的命令
# 为什么需要它：本机执行策略会变（2026-12-08 起禁止执行 bundle 外二进制），
# 老脚本依赖 ffmpeg/ffprobe 可执行文件，环境一变就整条管线失效。开跑前先跑这个。

SKILL=$(cd "$(dirname "$0")/.." && pwd)
S="$SKILL/scripts"
VIDEO="$1"

ok()   { printf '  [OK]   %s\n' "$1"; }
bad()  { printf '  [FAIL] %s\n' "$1"; }
warn() { printf '  [WARN] %s\n' "$1"; }

echo "=============================================="
echo " ohos-video-superres 环境体检 $(date '+%Y-%m-%d %H:%M')"
echo "=============================================="

# --- 1. FFmpeg 7 动态库（新管线的底座）---
FF_OK=0
if python3 -c "import sys;sys.path.insert(0,'$S');import ff" 2>/dev/null; then
  FF_OK=1; ok "FFmpeg 7 动态库可加载（av.libs）"
else
  bad "FFmpeg 7 动态库不可加载 —— 新管线全部不可用"
  echo "        修法：确认存在 \$FF_LIBS 或 /storage/Users/currentUser/av_try/av.libs"
fi

# --- 2. ffmpeg / ffprobe 可执行文件（老管线）---
CLI_OK=0
for c in /storage/Users/currentUser/bin/ffmpeg "$(command -v ffmpeg 2>/dev/null)"; do
  [ -n "$c" ] || continue
  if "$c" -version >/dev/null 2>&1; then CLI_OK=1; ok "ffmpeg CLI 可执行: $c"; break; fi
done
if [ "$CLI_OK" = 0 ]; then
  bad "ffmpeg/ffprobe 不可执行（EPERM）—— 老脚本 sr_y2x.js / sr_x4.js / probe.sh / join.sh 失效"
  echo "        这是 2026-12-08 起的执行策略，不是文件坏了。用新的 _py 脚本，别试图修 ffmpeg"
fi

# --- 3. ONNX Runtime ---
ORT_OK=0
if node -e "require('$SKILL/node_modules/@ohos-ports/onnxruntime-node')" >/dev/null 2>&1; then
  ORT_OK=1; ok "ONNX Runtime 可加载"
else
  bad "ONNX Runtime 不可加载 —— 超分管线不可用（重跑 setup.sh 或检查 node_modules）"
fi

# --- 4. 内存 / 磁盘 ---
MEM=$(python3 - <<'PY'
try:
    m=dict(l.split(':',1) for l in open('/proc/meminfo').read().splitlines())
    print(int(m['MemAvailable'].split()[0])//1024)
except Exception: print(0)
PY
)
DISK=$(python3 - <<'PY'
import os
s=os.statvfs('/storage/Users/currentUser'); print(int(s.f_bavail*s.f_frsize/1048576))
PY
)
echo "  内存可用 ${MEM} MB / 磁盘可用 ${DISK} MB"
[ "$MEM" -lt 800 ] && warn "内存偏低，超分会很慢甚至被 OOM 杀"

# --- 5. 片源（可选）---
if [ -n "$VIDEO" ]; then
  [ -f "$VIDEO" ] || { bad "片源不存在: $VIDEO"; exit 1; }
  echo "----------------------------------------------"
  echo " 片源探测"
  INFO=$(python3 "$S/probe2.py" "$VIDEO" 2>/dev/null)
  [ -n "$INFO" ] || { bad "probe2.py 失败"; exit 1; }
  echo "$INFO"
  W=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['W'])")
  H=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['H'])")
  FPS=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['fps'])")
  NB=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['frames'])")
  CODEC=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['codec'])")
  PIX=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['pix_fmt'])")
  AUD=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print('yes' if d['audio'] else 'no')")
  SIZE=$(echo "$INFO" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['sizeMB'])")
  BASE=$(echo "$VIDEO" | sed 's/\.[^./]*$//')

  echo "----------------------------------------------"
  echo " 推荐管线"
  N=0

  if [ "$CODEC" != "h264" ]; then
    N=$((N+1))
    echo " $N) PPT/Office 兼容转码（片源是 $CODEC，插 PPT 多半不播）—— 必做"
    echo "    python3 $S/tc_h264.py \"$VIDEO\" \"${BASE}_H264.mp4\" 18 medium"
  fi
  if [ "$CODEC" = "h264" ] && [ "$PIX" = "yuv420p" ]; then
    ok "片源已是 H.264 + yuv420p，PPT 可直接播；只要不放大，不必转码"
  fi

  if [ "$ORT_OK" = 1 ] && [ "$FF_OK" = 1 ]; then
    N=$((N+1))
    echo " $N) 2x 快速超分（ESPCN，≈3 fps，$NB 帧约 $((NB/3/60)) 分钟）"
    echo "    node $S/sr_y2x_py.js '{\"src\":\"$VIDEO\",\"out\":\"${BASE}_2x.mp4\",\"crf\":18,\"preset\":\"medium\",\"threads\":12}'"
    if [ "$MEM" -ge 1500 ] && [ "$NB" -lt 4000 ]; then
      N=$((N+1))
      echo " $N) 4x 高质量超分（Real-ESRGAN→2x 输出，≈0.11 fps，$NB 帧约 $((NB/300)) 小时）"
      echo "    node $S/sr_x4_py.js '{\"src\":\"$VIDEO\",\"shardDir\":\"./shards_4x\",\"outScale\":2,\"threads\":12,\"shardFrames\":200,\"crf\":20,\"preset\":\"veryfast\"}' > log 2>&1 &"
      echo "    python3 $S/join2.py ./shards_4x \"$VIDEO\" \"${BASE}_4x.mp4\""
    else
      warn "4x 不建议：内存 ${MEM}MB（需 ≥1500）或帧数 $NB 太多（>4000 帧要 10 小时以上）"
    fi
  fi
  [ "$CLI_OK" = 1 ] || echo " 注：只要锐化（scale=lanczos+unsharp）的老路子需要 ffmpeg CLI，当前不可用"

  [ "$N" = 0 ] && warn "没有可跑的管线，先按上面 FAIL 项修环境"
  echo "----------------------------------------------"
  echo " 偏色风险：$PIX$( [ "$PIX" = "yuv420p" ] || echo ' （非 8bit yuv420p，解码时会自动转 yuv420p）')"
  echo " 音轨：$AUD$( [ "$AUD" = "no" ] && echo ' （无音轨，输出也不会有的）')"
  echo " 体积：${SIZE} MB / 输出将写入片源同目录"
fi

echo "=============================================="
echo " 结论：$( [ "$FF_OK" = 1 ] && echo '新管线可用' || echo '新管线不可用' ) / $( [ "$ORT_OK" = 1 ] && echo 'AI 推理可用' || echo 'AI 推理不可用' ) / $( [ "$CLI_OK" = 1 ] && echo '老管线可用' || echo '老管线失效' )"
