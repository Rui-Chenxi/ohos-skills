// ESPCN 2x 视频超分：只对 Y 亮度通道推理，UV 双线性放大，全程 yuv420p 无色彩往返
// 单帧约 0.3s（854x474 输入 / 12 线程），适合"要快、要清晰"的常规用途
// 用法: node sr_y2x.js '<json>'
// 必需: src out    可选: model W H fps scale crf preset threads seekSec limitSec audio
const ort = require('@ohos-ports/onnxruntime-node');
const { spawn, spawnSync } = require('child_process');
const { once } = require('events');
const fs = require('fs');
const path = require('path');

const cfg = JSON.parse(process.argv[2]);
const FFMPEG = cfg.ffmpeg || '/storage/Users/currentUser/bin/ffmpeg';
const NICE = '/bin/nice';
const hasNice = fs.existsSync(NICE);
const ff = (args) => hasNice ? spawn(NICE, ['-n', '15', FFMPEG, ...args]) : spawn(FFMPEG, args);

function probe(p) {
  const r = spawnSync(FFMPEG.replace('ffmpeg', 'ffprobe'), ['-v', 'error', '-select_streams', 'v:0',
    '-show_entries', 'stream=width,height,r_frame_rate', '-show_entries', 'format=duration',
    '-of', 'csv=p=0', p], { encoding: 'utf8' });
  const out = (r.stdout || '').trim().split('\n').filter(Boolean);
  const s = (out[0] || '').split(',');
  const dur = parseFloat((out[1] || '0').split(',')[0]) || 0;
  const [num, den] = (s[2] || '30/1').split('/').map(Number);
  return { W: parseInt(s[0], 10), H: parseInt(s[1], 10), fps: den ? num / den : 30, dur };
}

const meta = (!cfg.W || !cfg.H) ? probe(cfg.src) : { W: cfg.W, H: cfg.H, fps: cfg.fps || 30, dur: 0 };
const W = cfg.W || meta.W, H = cfg.H || meta.H, fps = cfg.fps || meta.fps;
const scale = cfg.scale || 2;
const OW = W * scale, OH = H * scale;
const cw = W >> 1, ch = H >> 1;
const IN_F = Math.round(W * H * 1.5);

// UV 双线性放大（色度平面很小，比最近邻只慢几毫秒，但边缘无锯齿）
function upPlane(srcBuf, sOff, sw, sh, sc) {
  const dw = sw * sc, dh = sh * sc;
  const dst = Buffer.allocUnsafe(dw * dh);
  for (let y = 0; y < dh; y++) {
    const sy = y / sc, y0 = Math.min(sh - 1, Math.floor(sy)), y1 = Math.min(sh - 1, y0 + 1);
    const fy = sy - y0, r0 = sOff + y0 * sw, r1 = sOff + y1 * sw, o = y * dw;
    for (let x = 0; x < dw; x++) {
      const sx = x / sc, x0 = Math.min(sw - 1, Math.floor(sx)), x1 = Math.min(sw - 1, x0 + 1);
      const fx = sx - x0;
      const a = srcBuf[r0 + x0], b = srcBuf[r0 + x1], c = srcBuf[r1 + x0], d = srcBuf[r1 + x1];
      const top = a + (b - a) * fx, bot = c + (d - c) * fx;
      dst[o + x] = top + (bot - top) * fy;
    }
  }
  return dst;
}

async function* readFrames(stream, size) {
  let buf = Buffer.alloc(0);
  for await (const chunk of stream) {
    buf = buf.length ? Buffer.concat([buf, chunk]) : chunk;
    while (buf.length >= size) { yield buf.subarray(0, size); buf = buf.subarray(size); }
  }
}

function muxAudio(video, src, out) {
  const tmp = out.replace(/\.mp4$/i, '') + '.mux.mp4';
  const r = spawnSync(FFMPEG, ['-v', 'error', '-y', '-i', video, '-i', src,
    '-map', '0:v:0', '-map', '1:a:0?', '-c', 'copy', '-movflags', '+faststart', '-shortest', tmp]);
  if (r.status === 0 && fs.existsSync(tmp)) { fs.renameSync(tmp, out); return true; }
  return false;
}

(async () => {
  const sess = await ort.InferenceSession.create(cfg.model, {
    executionProviders: ['cpu'], graphOptimizationLevel: 'all',
    intraOpNumThreads: cfg.threads || 12,
  });

  const decArgs = ['-v', 'error', '-threads', '2'];
  if (cfg.seekSec) decArgs.push('-ss', String(cfg.seekSec));
  decArgs.push('-i', cfg.src);
  if (cfg.limitSec) decArgs.push('-t', String(cfg.limitSec));
  decArgs.push('-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-');
  const dec = ff(decArgs);

  const enc = ff(['-v', 'error', '-y',
    '-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-s', `${OW}x${OH}`, '-r', String(fps), '-i', '-',
    '-c:v', 'libx264', '-crf', String(cfg.crf || 18), '-preset', cfg.preset || 'medium',
    '-pix_fmt', 'yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709',
    '-color_trc', 'bt709', '-color_range', 'tv', '-threads', '2', cfg.outVideo || cfg.out]);

  const plane = new Float32Array(W * H);
  const yDst = Buffer.allocUnsafe(OW * OH);
  const uvW = cw * scale, uvH = ch * scale;

  let frames = 0;
  const t0 = Date.now();

  for await (const fr of readFrames(dec.stdout, IN_F)) {
    for (let i = 0, n = W * H; i < n; i++) plane[i] = fr[i] / 255;
    const res = await sess.run({ [sess.inputNames[0]]: new ort.Tensor('float32', plane, [1, 1, H, W]) });
    const yOut = res[sess.outputNames[0]].data;
    for (let i = 0, n = OW * OH; i < n; i++) {
      const v = yOut[i] * 255;
      yDst[i] = v < 0 ? 0 : v > 255 ? 255 : v;
    }
    const uDst = upPlane(fr, W * H, cw, ch, scale);
    const vDst = upPlane(fr, W * H + cw * ch, cw, ch, scale);
    if (!enc.stdin.write(Buffer.concat([yDst, uDst, vDst]))) await once(enc.stdin, 'drain');

    frames++;
    if (frames % 100 === 0) {
      const el = (Date.now() - t0) / 1000;
      process.stderr.write(`frame ${frames} ${el.toFixed(0)}s ${(frames / el).toFixed(1)}fps\n`);
    }
  }

  enc.stdin.end();
  await once(enc, 'exit');
  const el = (Date.now() - t0) / 1000;
  process.stderr.write(`encode done ${frames} frames in ${el.toFixed(1)}s (${(frames / el).toFixed(1)} fps)\n`);

  if (cfg.audio !== false) {
    const ok = muxAudio(cfg.outVideo || cfg.out, cfg.src, cfg.out);
    process.stderr.write(ok ? `audio muxed -> ${cfg.out}\n` : 'audio mux failed (video kept, no audio)\n');
  }

  const st = fs.statSync(cfg.out);
  process.stderr.write(`OUT ${OW}x${OH} ${(st.size / 1048576).toFixed(0)}MB ${cfg.out}\n`);
})().catch(e => { console.error('ERR', e && e.stack || e); process.exit(1); });
