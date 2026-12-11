// Real-ESRGAN 4x 视频超分（分片 + 断点续跑）—— 无 ffmpeg CLI 版
// 解码/编码由 python3 pipe_dec.py / pipe_enc.py 进程内调 FFmpeg 7 完成。
// 极慢：854x474 单帧约 5-9s（12 线程），6968 帧约 10-16 小时；可用内存 <1.5GB 会 OOM。
//
// 用法: node sr_x4_py.js '<json>'
// 必需: src shardDir
// 可选: model crf preset threads shardFrames outScale limitSec W H fps totalFrames
//
// 跑完用: python3 join2.py <分片目录> <原片> <输出.mp4>

const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const cfg = JSON.parse(process.argv[2]);
const SCRIPTS = __dirname;
const PY = cfg.python || 'python3';
const S = 4;                        // 模型原生倍数
const OS = cfg.outScale || 2;       // 成品倍数（4x 超采样后盒式降采样）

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
  throw new Error('ONNX Runtime 加载失败: ' + (lastErr && lastErr.message));
}

function probe(p) {
  const r = spawnSync(PY, [path.join(SCRIPTS, 'probe2.py'), p], { encoding: 'utf8' });
  if (r.status !== 0) throw new Error('probe2.py 失败: ' + (r.stderr || '').slice(-400));
  return JSON.parse(r.stdout.trim().split('\n').pop());
}

function modelPath(m) {
  if (m && fs.existsSync(m)) return m;
  const def = path.join(SCRIPTS, '..', 'assets', 'models', m || 'realesr-general-x4v3.onnx');
  if (fs.existsSync(def)) return def;
  throw new Error('模型不存在: ' + (m || 'realesr-general-x4v3.onnx'));
}

const meta = (cfg.W && cfg.H) ? { W: cfg.W, H: cfg.H, fps: cfg.fps || 30, frames: cfg.totalFrames || 0 } : probe(cfg.src);
const W = meta.W, H = meta.H, fps = cfg.fps || meta.fps;
const IW = W * S, IH = H * S;
const OW = W * OS, OH = H * OS;
if (OW % 2 || OH % 2) throw new Error('输出尺寸必须偶数: ' + OW + 'x' + OH);
const HW = W * H, IWHW = IW * IH, OWHW = OW * OH;
const IN_F = W * H * 3;
const OUT_F = OW * OH * 3;
const SHARD = cfg.shardFrames || 200;
const total = cfg.totalFrames || meta.frames || 0;

fs.mkdirSync(cfg.shardDir, { recursive: true });
const logP = path.join(cfg.shardDir, 'run.log');
const log = (m) => fs.appendFileSync(logP, `[${new Date().toISOString()}] ${m}\n`);

const rgbF = new Float32Array(3 * HW);
const bufPool = [Buffer.allocUnsafe(OUT_F), Buffer.allocUnsafe(OUT_F), Buffer.allocUnsafe(OUT_F)];

function interToPlanar(buf) {
  const k = 1 / 255;
  for (let i = 0, p = 0; i < HW; i++, p += 3) {
    rgbF[i] = buf[p] * k;
    rgbF[HW + i] = buf[p + 1] * k;
    rgbF[2 * HW + i] = buf[p + 2] * k;
  }
}

function planarToInter(data, dst) {
  const k = IW / OW;
  if (k === 1) {
    for (let i = 0, p = 0; i < OWHW; i++, p += 3) {
      const r = data[i] * 255, g = data[IWHW + i] * 255, b = data[2 * IWHW + i] * 255;
      dst[p] = r < 0 ? 0 : r > 255 ? 255 : r;
      dst[p + 1] = g < 0 ? 0 : g > 255 ? 255 : g;
      dst[p + 2] = b < 0 ? 0 : b > 255 ? 255 : b;
    }
    return;
  }
  const inv = 255 / (k * k);       // k=2 → 2x2 盒式平均
  for (let y = 0; y < OH; y++) {
    const r0 = y * k * IW, r1 = r0 + IW;
    for (let x = 0; x < OW; x++) {
      const i0 = r0 + x * k, i1 = i0 + 1, i2 = r1 + x * k, i3 = i2 + 1;
      const p = (y * OW + x) * 3;
      dst[p] = (data[i0] + data[i1] + data[i2] + data[i3]) * inv;
      dst[p + 1] = (data[IWHW + i0] + data[IWHW + i1] + data[IWHW + i2] + data[IWHW + i3]) * inv;
      dst[p + 2] = (data[2 * IWHW + i0] + data[2 * IWHW + i1] + data[2 * IWHW + i2] + data[2 * IWHW + i3]) * inv;
    }
  }
}

async function* readFrames(stream, size) {
  let buf = Buffer.alloc(0);
  for await (const chunk of stream) {
    buf = buf.length ? Buffer.concat([buf, chunk]) : chunk;
    while (buf.length >= size) { yield buf.subarray(0, size); buf = buf.subarray(size); }
  }
}

const sPath = (i) => path.join(cfg.shardDir, `s_${String(i).padStart(3, '0')}.mp4`);
const dPath = (i) => sPath(i) + '.done';

function openEnc(i) {
  return spawn(PY, [path.join(SCRIPTS, 'pipe_enc.py'), sPath(i), '-', String(OW), String(OH),
    String(fps), String(cfg.crf || 20), cfg.preset || 'veryfast', '--pix', 'rgb24', '--quiet'],
    { stdio: ['pipe', 'ignore', 'inherit'] });
}

(async () => {
  const ort = loadOrt();
  let startShard = 0, resumeFrames = 0;
  for (let i = 0; ; i++) {
    if (fs.existsSync(dPath(i))) {
      resumeFrames += parseInt(fs.readFileSync(dPath(i), 'utf8').trim(), 10) || 0;
      startShard = i + 1;
    } else {
      if (fs.existsSync(sPath(i))) { try { fs.unlinkSync(sPath(i)); } catch (e) { } }
      break;
    }
  }
  log(`=== start: resume shard ${startShard}, skip ${resumeFrames}/${total || '?'} frames`);

  const sess = await ort.InferenceSession.create(modelPath(cfg.model), {
    executionProviders: ['cpu'], graphOptimizationLevel: 'all',
    intraOpNumThreads: cfg.threads || 12,
  });

  const decArgs = [path.join(SCRIPTS, 'pipe_dec.py'), cfg.src, '--pix', 'rgb24'];
  if (resumeFrames) decArgs.push('--start', String(resumeFrames));
  if (cfg.limitSec) decArgs.push('--limit', String(Math.round(cfg.limitSec * fps)));
  const dec = spawn(PY, decArgs, { stdio: ['ignore', 'pipe', 'inherit'] });

  let idx = resumeFrames, shard = startShard, enc = null, shardCount = 0;
  const t0 = Date.now();
  let processed = 0;

  for await (const fr of readFrames(dec.stdout, IN_F)) {
    if (idx % SHARD === 0) { enc = openEnc(shard); shardCount = 0; }

    interToPlanar(fr);
    const res = await sess.run({ [sess.inputNames[0]]: new ort.Tensor('float32', rgbF, [1, 3, H, W]) });
    const ob = bufPool.pop();
    planarToInter(res[sess.outputNames[0]].data, ob);

    const ok = enc.stdin.write(ob, () => bufPool.push(ob));
    if (!ok) await new Promise((r) => enc.stdin.once('drain', r));
    idx++; processed++; shardCount++;

    if (idx % SHARD === 0) {
      enc.stdin.end();
      await new Promise((r) => enc.once('exit', r));
      if (!fs.existsSync(sPath(shard))) throw new Error('分片未生成: ' + sPath(shard));
      fs.writeFileSync(dPath(shard), String(shardCount));
      const fpsNow = processed / ((Date.now() - t0) / 1000);
      log(`shard ${shard} done (${shardCount}f), total ${idx}, ${fpsNow.toFixed(3)} fps` +
        (total ? `, eta ${((total - idx) / fpsNow / 60).toFixed(0)} min` : ''));
      shard++; enc = null;
    } else if (processed % 20 === 0) {
      const fpsNow = processed / ((Date.now() - t0) / 1000);
      log(`progress ${idx}${total ? '/' + total : ''} ${fpsNow.toFixed(3)} fps` +
        (total ? ` eta ${((total - idx) / fpsNow / 60).toFixed(0)} min` : ''));
    }
  }

  if (enc) {
    enc.stdin.end();
    await new Promise((r) => enc.once('exit', r));
    if (fs.existsSync(sPath(shard))) {
      fs.writeFileSync(dPath(shard), String(shardCount));
      log(`final shard ${shard} done (${shardCount}f)`);
    }
  }
  log(`=== ALL DONE: ${idx} frames. 用 join2.py 拼接并回填音轨`);
})().catch((e) => { log('ERR ' + ((e && e.stack) || e)); console.error('ERR', e); process.exit(1); });
