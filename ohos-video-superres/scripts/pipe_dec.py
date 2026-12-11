#!/usr/bin/env python3
"""解码器桥：把任意输入视频解码成 yuv420p rawvideo 写到 stdout。

替代已失效的 ffmpeg CLI（`ffmpeg -f rawvideo -pix_fmt yuv420p -`），供超分脚本
（sr_y2x_py.js / sr_x4_py.js）当解码端用。进程内 ctypes 调 FFmpeg 7。

用法:
  python3 pipe_dec.py <输入> [--start N] [--limit N] [--size WxH] [--quiet]

  --start N   跳过前 N 帧（续跑）
  --limit N   最多输出 N 帧
  --size WxH  解码后缩放到该尺寸再输出（默认原始尺寸）
  --pix FMT   输出像素格式：yuv420p（默认）或 rgb24

stdout = 连续 rawvideo（yuv420p, W*H*3/2 字节/帧）
stderr = 进度与诊断
"""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff import *


def parse():
    a = sys.argv[1:]
    src = a[0]
    start = limit = 0
    size = None
    pix = 'yuv420p'
    quiet = False
    i = 1
    while i < len(a):
        if a[i] == '--start':
            start = int(a[i + 1]); i += 2
        elif a[i] == '--limit':
            limit = int(a[i + 1]); i += 2
        elif a[i] == '--size':
            size = tuple(int(x) for x in a[i + 1].lower().split('x')); i += 2
        elif a[i] == '--pix':
            pix = a[i + 1]; i += 2
        elif a[i] == '--quiet':
            quiet = True; i += 1
        else:
            raise SystemExit('unknown arg: ' + a[i])
    return src, start, limit, size, pix, quiet


def main():
    src, start, limit, size, pix, quiet = parse()
    pix_id = {'yuv420p': 0, 'rgb24': 2}[pix]
    out = sys.stdout.buffer

    inctx = c_void_p()
    check(avformat_open_input(ctypes.byref(inctx), src.encode(), None, None), 'open_input')
    check(avformat_find_stream_info(inctx, None), 'find_stream_info')
    streams = fmt_ctx_info(inctx)

    v_idx = -1
    for i, s in enumerate(streams):
        ci = codecpar_info(s['codecpar'])
        if ci['codec_type'] == AVMEDIA_TYPE_VIDEO:
            v_idx = i
            break
    if v_idx < 0:
        raise SystemExit('no video stream')

    vcp = codecpar_info(streams[v_idx]['codecpar'])
    SW, SH, SFMT = vcp['width'], vcp['height'], vcp['format']
    OW, OH = size if size else (SW, SH)

    dec_codec = avcodec_find_decoder(vcp['codec_id'])
    dec = avcodec_alloc_context3(dec_codec)
    check(avcodec_parameters_to_context(dec, streams[v_idx]['codecpar']), 'dec params')
    check(avcodec_open2(dec, dec_codec, None), 'dec open')

    sws = None
    if (SW, SH, SFMT) != (OW, OH, pix_id):
        sws = sws_getContext(SW, SH, SFMT, OW, OH, pix_id,
                             SWS_BICUBIC, None, None, None)
        if not sws:
            raise SystemExit('sws_getContext failed %dx%d fmt=%d -> %dx%d %s' % (SW, SH, SFMT, OW, OH, pix))

    ofrm = av_frame_alloc()
    set_i32(ofrm, 104, OW)
    set_i32(ofrm, 108, OH)
    set_i32(ofrm, 116, pix_id)
    check(av_frame_get_buffer(ofrm, 32), 'frame buffer')
    ofi = frame_info(ofrm)
    cw, ch = (OW + 1) // 2, (OH + 1) // 2

    sys.stderr.write('DEC src=%dx%d fmt=%d out=%dx%d %s\n' % (SW, SH, SFMT, OW, OH, pix))
    sys.stderr.flush()

    pkt = av_packet_alloc()
    frm = av_frame_alloc()
    n = 0          # 已解码帧计数
    emitted = 0
    t0 = time.time()

    def emit(f):
        if sws:
            sf = frame_info(f)
            sdp, sls = frame_arrays(sf)
            ddp, dls = frame_arrays(ofi)
            check(sws_scale(sws, sdp, sls, 0, SH, ddp, dls), 'sws_scale')
        elif pix_id == 0:
            for p in range(3):
                pw, ph = ((OW, OH), (cw, ch), (cw, ch))[p]
                for y in range(ph):
                    ctypes.memmove(ofi['data'][p] + y * ofi['linesize'][p],
                                   frame_info(f)['data'][p] + y * frame_info(f)['linesize'][p], pw)
        buf = bytearray(OW * OH * 3 if pix_id == 2 else OW * OH * 3 // 2)
        off = 0
        if pix_id == 2:
            w3 = OW * 3
            for y in range(OH):
                ctypes.memmove((ctypes.c_char * w3).from_buffer(buf, off),
                               ofi['data'][0] + y * ofi['linesize'][0], w3)
                off += w3
        elif pix_id == 0:
            for p in range(3):
                pw, ph = ((OW, OH), (cw, ch), (cw, ch))[p]
                for y in range(ph):
                    ctypes.memmove((ctypes.c_char * pw).from_buffer(buf, off),
                                   ofi['data'][p] + y * ofi['linesize'][p], pw)
                    off += pw
        out.write(bytes(buf))

    while True:
        r = av_read_frame(inctx, pkt)
        if r < 0:
            break
        pi = packet_info(pkt)
        if pi['stream_index'] != v_idx:
            av_packet_unref(pkt)
            continue
        check(avcodec_send_packet(dec, pkt), 'send_packet(dec)')
        av_packet_unref(pkt)
        while True:
            r2 = avcodec_receive_frame(dec, frm)
            if r2 == EAGAIN or r2 == AVERROR_EOF:
                break
            check(r2, 'receive_frame(dec)')
            if n >= start:
                if limit and emitted >= limit:
                    av_frame_unref(frm)
                    break
                emit(frm)
                emitted += 1
                if emitted % 100 == 0:
                    el = time.time() - t0
                    sys.stderr.write('dec %d frames %.1ffps\n' % (emitted, emitted / max(el, 1e-6)))
                    sys.stderr.flush()
            n += 1
            av_frame_unref(frm)
        if limit and emitted >= limit:
            break

    # 解码器 flush：补齐尾部残留帧
    avcodec_send_packet(dec, None)
    while True:
        r2 = avcodec_receive_frame(dec, frm)
        if r2 == EAGAIN or r2 == AVERROR_EOF:
            break
        check(r2, 'receive_frame(flush)')
        if n >= start and not (limit and emitted >= limit):
            emit(frm)
            emitted += 1
        n += 1
        av_frame_unref(frm)

    out.flush()
    avformat_close_input(ctypes.byref(inctx))
    el = time.time() - t0
    sys.stderr.write('DEC done decoded=%d emitted=%d in %.1fs\n' % (n, emitted, el))
    sys.stderr.flush()
    sys.stderr.write('META %dx%d %s\n' % (OW, OH, pix))



if __name__ == '__main__':
    main()
