// ESPCN 2x 视频超分 —— 无 ffmpeg CLI 版（2026-12-08 起本机禁止执行 bundle 外二进制）
// 解码/编码改由 python3 pipe_dec.py / pipe_enc.py 进程内调 FFmpeg 7（ctypes）完成，
// 本脚本只负责 Y 通道 ONNX 推理 + UV 双线性放大。
//
// 用法: node sr_y2x_py.js '<json>'
// 必需: src out
// 可选: model scale crf preset threads seekSec limitSec audio W H fps
//
// 与老脚本 sr_y2x.js 的行为差异：不再依赖任何 ffmpeg 可执行文件；其余参数含义一致。

const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

const cfg = JSON.parse(process.argv[2]);
const SCRIPTS = __dirname;
const PY = cfg.python || 'python3';

function loadOrt() {
  const cands = [
    '@ohos-ports/onnxruntime-node',
    path.join(SCRIPTS, '..', 'node_modules', '@ohos-ports', 'onnxruntime-node'),
    '/storage/Users/currentUser/.workbuddy/skills/ohos-video-superres/node_modules/@ohos-ports/onnxruntime-node',
  ];
  let lastErr;
  for (const c of cands) {
    try { return require(c); } catch (e) { lastErr = e; }
  }
  throw new Error('ONNX Runtime 加载失败（试过 ' + cands.length + ' 个路径）: ' + (lastErr && lastErr.message));
}

function probe(p) {
  const r = require('child_process').spawnSync(PY, [path.join(SCRIPTS, 'probe2.py'), p], { encoding: 'utf8' });
  if (r.status !== 0) throw new Error('probe2.py 失败: ' + (r.stderr || '').slice(-400));
  return JSON.parse(r.stdout.trim().split('\n').pop());
}

function modelPath(m) {
  if (m && fs.existsSync(m)) return m;
  const def = path.join(SCRIPTS, '..', 'assets', 'models', m || 'espcn-x2.onnx');
  if (fs.existsSync(def)) return def;
  throw new Error('模型不存在: ' + (m || '(默认 espcn-x2.onnx)'));
}

// UV 双线性放大（色度平面小，比最近邻只慢几毫秒，边缘无锯齿）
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

(async () => {
  const ort = loadOrt();
  const meta = (cfg.W && cfg.H) ? { W: cfg.W, H: cfg.H, fps: cfg.fps || 30 } : probe(cfg.src);
  const W = meta.W, H = meta.H, fps = cfg.fps || meta.fps;
  const scale = cfg.scale || 2;
  const OW = W * scale, OH = H * scale;
  if (OW % 2 || OH % 2) throw new Error('输出尺寸必须为偶数: ' + OW + 'x' + OH);
  const cw = W >> 1, ch = H >> 1;
  const IN_F = Math.round(W * H * 1.5);

  const sess = await ort.InferenceSession.create(modelPath(cfg.model), {
    executionProviders: ['cpu'], graphOptimizationLevel: 'all',
    intraOpNumThreads: cfg.threads || 12,
  });

  const decArgs = [path.join(SCRIPTS, 'pipe_dec.py'), cfg.src];
  if (cfg.seekSec) decArgs.push('--start', String(Math.round(cfg.seekSec * fps)));
  if (cfg.limitSec) decArgs.push('--limit', String(Math.round(cfg.limitSec * fps)));
  const dec = spawn(PY, decArgs, { stdio: ['ignore', 'pipe', 'inherit'] });

  const enc = spawn(PY, [path.join(SCRIPTS, 'pipe_enc.py'), cfg.out,
    cfg.audio === false ? '-' : cfg.src, String(OW), String(OH), String(fps),
    String(cfg.crf || 18), cfg.preset || 'medium'],
    { stdio: ['pipe', 'ignore', 'inherit'] });

  dec.on('exit', (c) => { if (c) process.stderr.write('WARN pipe_dec exit ' + c + '\n'); });
  enc.on('exit', (c) => process.stderr.write('pipe_enc exit ' + c + '\n'));

  const plane = new Float32Array(W * H);
  const yDst = Buffer.allocUnsafe(OW * OH);

  let frames = 0;
  const t0 = Date.now();

  for await (const fr of readFrames(dec.stdout, IN_F)) {
    for (let i = 0, n = W * H; i < n; i++) plane[i] = fr[i] / 255;
    const tensor = new ort.Tensor('float32', plane, [1, 1, H, W]);
    const res = await sess.run({ [sess.inputNames[0]]: tensor });
    const yOut = res[sess.outputNames[0]].data;
    for (let i = 0, n = OW * OH; i < n; i++) {
      const v = yOut[i] * 255;
      yDst[i] = v < 0 ? 0 : v > 255 ? 255 : v;
    }
    const uDst = upPlane(fr, W * H, cw, ch, scale);
    const vDst = upPlane(fr, W * H + cw * ch, cw, ch, scale);
    if (!enc.stdin.write(Buffer.concat([yDst, uDst, vDst]))) {
      await new Promise((r) => enc.stdin.once('drain', r));
    }

    frames++;
    if (frames % 100 === 0) {
      const el = (Date.now() - t0) / 1000;
      process.stderr.write(`frame ${frames} ${el.toFixed(0)}s ${(frames / el).toFixed(2)}fps\n`);
    }
  }

  enc.stdin.end();
  await new Promise((r) => enc.once('exit', r));
  const el = (Date.now() - t0) / 1000;
  if (!fs.existsSync(cfg.out)) throw new Error('输出文件未生成，看上面 pipe_enc 的报错');
  const st = fs.statSync(cfg.out);
  process.stderr.write(`DONE ${frames} frames ${el.toFixed(0)}s (${(frames / el).toFixed(2)}fps) ` +
    `${OW}x${OH} ${(st.size / 1048576).toFixed(0)}MB -> ${cfg.out}\n`);
})().catch((e) => { console.error('ERR', (e && e.stack) || e); process.exit(1); });
