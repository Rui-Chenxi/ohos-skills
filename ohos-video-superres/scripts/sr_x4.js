// Real-ESRGAN 4x 视频超分（分片 + 断点续跑）
// 质量明显高于 ESPCN，但极慢：854x474 单帧约 4.4-5.5s（12 线程），6968 帧约 10-12 小时
// 内存吃紧：每帧 ORT 输出张量约 78MB(float32, 3416x1896x3)，可用内存 <1.5GB 会被 OOM 杀掉
// 用法: node sr_x4.js '<json>'
// 必需: src shardDir model W H fps   可选: crf preset threads shardFrames outScale limitSec
const ort = require('@ohos-ports/onnxruntime-node');
const { spawn, spawnSync } = require('child_process');
const { once } = require('events');
const fs = require('fs');
const path = require('path');

const FFMPEG = '/storage/Users/currentUser/bin/ffmpeg';
const FFPROBE = FFMPEG.replace('ffmpeg', 'ffprobe');
const NICE = '/bin/nice';
const cfg = JSON.parse(process.argv[2]);
const { src, shardDir, model, W, H, fps } = cfg;

const S = 4;                        // 模型原生倍数
const OS = cfg.outScale || 2;       // 成品倍数（4x 超采样后盒式降采样）
const IW = W * S, IH = H * S;
const OW = W * OS, OH = H * OS;
const HW = W * H, IWHW = IW * IH, OWHW = OW * OH;
const IN_F = W * H * 3;
const OUT_F = OW * OH * 3;
const SHARD = cfg.shardFrames || 200;

fs.mkdirSync(shardDir, { recursive: true });
const logP = path.join(shardDir, 'run.log');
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
  const inv = 255 / (k * k);       // k=2 → 2x2 盒式平均，抗锯齿更干净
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

const sPath = (i) => path.join(shardDir, `s_${String(i).padStart(3, '0')}.mp4`);
const dPath = (i) => sPath(i) + '.done';

function probeFrames(p) {
  const r = spawnSync(FFPROBE, ['-v', 'error', '-count_packets', '-select_streams', 'v:0',
    '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', p], { encoding: 'utf8' });
  return parseInt((r.stdout || '').trim(), 10) || 0;
}

function openEnc(i) {
  const args = ['-v', 'error', '-y',
    '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', `${OW}x${OH}`, '-r', String(fps), '-i', '-',
    '-c:v', 'libx264', '-crf', String(cfg.crf || 20), '-preset', cfg.preset || 'veryfast',
    '-pix_fmt', 'yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709',
    '-color_trc', 'bt709', '-color_range', 'tv', '-threads', '2', sPath(i)];
  return spawn(NICE, ['-n', '15', FFMPEG, ...args], { stdio: ['pipe', 'ignore', 'inherit'] });
}

(async () => {
  const total = cfg.totalFrames || 0;
  let startShard = 0, resumeFrames = 0;
  for (let i = 0; ; i++) {
    if (fs.existsSync(dPath(i))) { resumeFrames += probeFrames(sPath(i)); startShard = i + 1; }
    else {
      if (fs.existsSync(sPath(i))) { try { fs.unlinkSync(sPath(i)); } catch (e) { } }
      break;
    }
  }
  log(`=== start: resume shard ${startShard}, skip ${resumeFrames}/${total || '?'} frames`);

  const sess = await ort.InferenceSession.create(model, {
    executionProviders: ['cpu'], graphOptimizationLevel: 'all',
    intraOpNumThreads: cfg.threads || 12,
  });

  const decArgs = ['-v', 'error', '-threads', '2', '-i', src];
  if (cfg.limitSec) decArgs.push('-t', String(cfg.limitSec));
  decArgs.push('-vf', 'format=rgb24', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-');
  const dec = spawn(NICE, ['-n', '15', FFMPEG, ...decArgs], { stdio: ['ignore', 'pipe', 'inherit'] });

  let idx = 0, shard = startShard, enc = null, shardCount = 0;
  const t0 = Date.now();
  let processed = 0;

  for await (const fr of readFrames(dec.stdout, IN_F)) {
    if (idx < resumeFrames) { idx++; continue; }
    if (idx % SHARD === 0) { enc = openEnc(shard); shardCount = 0; }

    interToPlanar(fr);
    const res = await sess.run({ [sess.inputNames[0]]: new ort.Tensor('float32', rgbF, [1, 3, H, W]) });
    const ob = bufPool.pop();
    planarToInter(res[sess.outputNames[0]].data, ob);

    const ok = enc.stdin.write(ob, () => bufPool.push(ob));
    if (!ok) await once(enc.stdin, 'drain');
    idx++; processed++; shardCount++;

    if (idx % SHARD === 0) {
      enc.stdin.end();
      await once(enc, 'exit');
      fs.writeFileSync(dPath(shard), String(probeFrames(sPath(shard))));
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
    await once(enc, 'exit');
    fs.writeFileSync(dPath(shard), String(probeFrames(sPath(shard))));
    log(`final shard ${shard} done (${shardCount}f)`);
  }
  log(`=== ALL DONE: ${idx} frames. 用 join.sh 拼接`);
})().catch(e => { log('ERR ' + (e && e.stack || e)); process.exit(1); });
