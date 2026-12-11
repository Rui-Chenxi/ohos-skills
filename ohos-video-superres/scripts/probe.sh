#!/bin/sh
# 探测视频参数，输出可直接用于超分脚本的 JSON
# 用法: sh probe.sh <视频>
FFMPEG=${FFMPEG:-/storage/Users/currentUser/bin/ffmpeg}
FFPROBE=$(dirname "$FFMPEG")/ffprobe
[ -x "$FFPROBE" ] || FFPROBE=$(command -v ffprobe)

"$FFPROBE" -v error -select_streams v:0 \
  -show_entries stream=width,height,r_frame_rate,nb_frames,duration,codec_name,pix_fmt \
  -show_entries format=duration,size,bit_rate \
  -of json "$1" | python3 -c "
import json,sys
d=json.load(sys.stdin)
s=d['streams'][0]; f=d.get('format',{})
num,den=(s.get('r_frame_rate','30/1').split('/'))
fps=round(int(num)/int(den),3) if int(den) else 30
w,h=int(s['width']),int(s['height'])
dur=float(s.get('duration') or f.get('duration') or 0)
nb=s.get('nb_frames')
print(json.dumps({'W':w,'H':h,'fps':fps,'codec':s.get('codec_name'),
  'pix_fmt':s.get('pix_fmt'),'duration':round(dur,2),
  'frames':int(nb) if nb and nb.isdigit() else round(dur*fps),
  'sizeMB':round(int(f.get('size',0))/1048576,1),
  'out2x':'%dx%d'%(w*2,h*2),'out4x':'%dx%d'%(w*4,h*4)},ensure_ascii=False))
"
