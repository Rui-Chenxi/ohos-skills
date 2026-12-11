#!/bin/sh
# 拼接 Real-ESRGAN 分片并回填原片音轨
# 用法: sh join.sh <分片目录> <原片> <输出.mp4>
set -e

SHARD_DIR=$1
SRC=$2
OUT=$3
FFMPEG=${FFMPEG:-/storage/Users/currentUser/bin/ffmpeg}

[ -d "$SHARD_DIR" ] || { echo "ERROR: 分片目录不存在: $SHARD_DIR"; exit 1; }
[ -f "$SRC" ] || { echo "ERROR: 原片不存在: $SRC"; exit 1; }

LIST="$SHARD_DIR/concat_list.txt"
: > "$LIST"
N=0
for f in "$SHARD_DIR"/s_*.mp4; do
  [ -f "$f" ] || continue
  [ -f "$f.done" ] || { echo "  skip 未完成: $(basename "$f")"; continue; }
  echo "file '$f'" >> "$LIST"
  N=$((N+1))
done
[ "$N" -gt 0 ] || { echo "ERROR: 没有已完成的分片"; exit 1; }
echo "分片数: $N"

"$FFMPEG" -v warning -y -f concat -safe 0 -i "$LIST" -i "$SRC" \
  -map 0:v:0 -map 1:a:0? -c:v copy -c:a copy -movflags +faststart -shortest "$OUT"

VIDEO=$("$FFMPEG" -hide_banner -i "$OUT" 2>&1 | grep -o 'Video: .*' | head -1 | cut -c1-80) || true
echo "输出: $OUT"
echo "  $VIDEO"
ls -lh "$OUT" | awk '{print "  大小: "$5}'
