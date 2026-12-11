#!/usr/bin/env python3
"""编码器桥：从 stdin 读 yuv420p rawvideo，编码成 H.264 MP4，并回填原片音轨。

替代已失效的 ffmpeg CLI（`ffmpeg -f rawvideo -i - -c:v libx264 ...`），供超分脚本
当编码端用。进程内 ctypes 调 FFmpeg 7 + libx264。

两阶段：
  1. stdin 的 rawvideo -> libx264 -> 临时视频（无音轨）
  2. 临时视频 + 原片音轨（packet copy）按时间戳交织重封装 -> 成品，faststart

用法:
  python3 pipe_enc.py <输出.mp4> <音轨来源|-> <W> <H> <fps> [crf] [preset] [--quiet] [--pix yuv420p|rgb24]

stdin  = 连续 rawvideo（默认 yuv420p W*H*3/2 字节/帧；--pix rgb24 时 W*H*3）
"""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff import *


def parse():
    a = sys.argv[1:]
    quiet = '--quiet' in a
    a = [x for x in a if x != '--quiet']
    out, asrc = a[0], a[1]
    W, H = int(a[2]), int(a[3])
    fps = float(a[4])
    crf = a[5] if len(a) > 5 else '18'
    preset = a[6] if len(a) > 6 else 'medium'
    pix = 'yuv420p'
    if '--pix' in a:
        pix = a[a.index('--pix') + 1]
    return out, (None if asrc == '-' else asrc), W, H, fps, crf, preset, quiet, pix


def fix_audio_channelcount(path):
    """mov muxer 会把 mp4a 的 channelcount 写成 1（ASC 里是 2），按 ASC 修正。"""
    with open(path, 'r+b') as f:
        head = f.read(262144)
        i = head.find(b'mp4a')
        if i < 0:
            return False
        pos = i + 4 + 16
        if head[pos:pos + 2] == b'\x00\x01':
            f.seek(pos)
            f.write(b'\x00\x02')
            return True
    return False


def open_in(path):
    ctx = c_void_p()
    check(avformat_open_input(ctypes.byref(ctx), path.encode(), None, None), 'open ' + path)
    check(avformat_find_stream_info(ctx, None), 'find_stream_info ' + path)
    return ctx


def first_stream_of(ctx, want_type):
    for i, s in enumerate(fmt_ctx_info(ctx)):
        if codecpar_info(s['codecpar'])['codec_type'] == want_type:
            return i, s
    return -1, None


def compare_ts(pts_a, tb_a, pts_b, tb_b):
    """返回 -1/0/1，比较不同 time_base 下的时间戳（浮点足够，mp4 内部精度足够高）"""
    ta = pts_a * tb_a[0] / tb_a[1]
    tb_ = pts_b * tb_b[0] / tb_b[1]
    return -1 if ta < tb_ - 1e-6 else (1 if ta > tb_ + 1e-6 else 0)


# ---------------- 阶段 1：编码视频 ----------------
def encode_video(tmp_path, W, H, fps, crf, preset, log, pix='yuv420p'):
    # libx264 只吃 YUV，rgb24 输入用 sws 转成 yuv420p 再喂
    pix_id = AV_PIX_FMT_YUV420P
    in_rgb = (pix == 'rgb24')
    # time_base = 1/fps（秒/刻度），pts 以 1000 为步长，支持 20.003 这类非整数帧率
    # 注意：写成 (fps, 1) 是反的，会让时间戳放大 fps² 倍
    if abs(fps - round(fps)) < 0.05:      # 整数帧率走 (1,fps)，level 判定正常
        dtb, step = int(round(fps)), 1
    else:
        dtb, step = max(1, int(round(fps * 1000))), 1000
    tb = (1, dtb)

    enc_codec = avcodec_find_encoder_by_name(b'libx264')
    if not enc_codec:
        raise SystemExit('libx264 not available in av.libs')
    enc = avcodec_alloc_context3(enc_codec)
    set_i32(enc, 84, tb[0])
    set_i32(enc, 88, tb[1])
    set_i32(enc, 112, W)
    set_i32(enc, 116, H)
    set_i32(enc, 136, pix_id)
    for k, v in ((b'colorspace', b'bt709'), (b'color_primaries', b'bt709'),
                 (b'color_trc', b'bt709'), (b'color_range', b'tv')):
        av_opt_set(enc, k, v, 0)
    eopts = c_void_p()
    av_dict_set(ctypes.byref(eopts), b'preset', preset.encode(), 0)
    av_dict_set(ctypes.byref(eopts), b'crf', str(crf).encode(), 0)
    check(avcodec_open2(enc, enc_codec, ctypes.byref(eopts)), 'enc open')
    av_dict_free(ctypes.byref(eopts))
    enc_tb = (i32(enc, 84), i32(enc, 88))
    chk = avcodec_parameters_alloc()
    check(avcodec_parameters_from_context(chk, enc), 'enc params')
    log('ENC %dx%d %s tb=%s step=%d preset=%s crf=%s' % (W, H, pix, enc_tb, step, preset, crf))

    octx = c_void_p()
    check(avformat_alloc_output_context2(ctypes.byref(octx), None, b'mp4', tmp_path.encode()), 'alloc_out')
    ov = avformat_new_stream(octx, None)
    avcodec_parameters_copy(u64(ov, 16), chk)
    set_i32(ov, 32, enc_tb[0])
    set_i32(ov, 36, enc_tb[1])
    pb = c_void_p()
    check(avio_open(ctypes.byref(pb), tmp_path.encode(), 2), 'avio_open tmp')
    ctypes.memmove(addr_of(octx) + 32, ctypes.byref(c_void_p(pb.value)), 8)
    check(avformat_write_header(octx, None), 'write_header tmp')
    out_v_tb = fmt_ctx_info(octx)[0]['time_base']

    efrm = av_frame_alloc()
    set_i32(efrm, 104, W)
    set_i32(efrm, 108, H)
    set_i32(efrm, 116, pix_id)
    check(av_frame_get_buffer(efrm, 32), 'frame buffer')
    efi = frame_info(efrm)
    cw, chh = W // 2, H // 2
    rfrm = None
    sws_rgb = None
    if in_rgb:
        rfrm = av_frame_alloc()
        set_i32(rfrm, 104, W)
        set_i32(rfrm, 108, H)
        set_i32(rfrm, 116, 2)          # AV_PIX_FMT_RGB24
        check(av_frame_get_buffer(rfrm, 32), 'rgb frame buffer')
        sws_rgb = sws_getContext(W, H, 2, W, H, AV_PIX_FMT_YUV420P, SWS_BICUBIC, None, None, None)
        if not sws_rgb:
            raise SystemExit('sws_getContext rgb24->yuv420p failed')
    frame_size = W * H * 3 if in_rgb else W * H * 3 // 2
    epkt = av_packet_alloc()
    t0 = time.time()
    nfr = nout = 0

    def drain():
        nonlocal nout
        while True:
            r = avcodec_receive_packet(enc, epkt)
            if r == EAGAIN or r == AVERROR_EOF:
                break
            check(r, 'receive_packet(enc)')
            if i32(epkt, 64) == 0:
                set_i64(epkt, 64, 1)
            rescale(epkt, enc_tb, out_v_tb)
            av_interleaved_write_frame(octx, epkt)
            av_packet_unref(epkt)
            nout += 1

    stdin = sys.stdin.buffer
    while True:
        buf = stdin.read(frame_size)
        if not buf or len(buf) < frame_size:
            break
        sarr = (ctypes.c_char * len(buf)).from_buffer_copy(buf)
        saddr = ctypes.addressof(sarr)
        if in_rgb:
            w3 = W * 3
            rfi = frame_info(rfrm)
            for y in range(H):
                ctypes.memmove(rfi['data'][0] + y * rfi['linesize'][0], saddr + y * w3, w3)
            sdp, sls = frame_arrays(rfi)
            ddp, dls = frame_arrays(efi)
            check(sws_scale(sws_rgb, sdp, sls, 0, H, ddp, dls), 'sws_scale enc')
        else:
            off = 0
            for p in range(3):
                pw, ph = ((W, H), (cw, chh), (cw, chh))[p]
                for y in range(ph):
                    ctypes.memmove(efi['data'][p] + y * efi['linesize'][p], saddr + off, pw)
                    off += pw
        set_i64(efrm, 136, nfr * step)
        check(avcodec_send_frame(enc, efrm), 'send_frame(enc)')
        nfr += 1
        drain()
        if nfr % 200 == 0:
            el = time.time() - t0
            log('  enc %d frames %.1ffps out %d pkts' % (nfr, nfr / max(el, 1e-6), nout))

    check(avcodec_send_frame(enc, None), 'flush enc')
    drain()
    av_write_trailer(octx)
    avio_closep(ctypes.byref(pb))
    log('  阶段1 完成: %d 帧 / %d 包 %.1fs' % (nfr, nout, time.time() - t0))
    return nfr


# ---------------- 阶段 2：视频 + 音轨交织重封装 ----------------
def remux(tmp_video, asrc, out_path, log):
    vin = open_in(tmp_video)
    vi, vs = first_stream_of(vin, AVMEDIA_TYPE_VIDEO)
    if vi < 0:
        raise SystemExit('临时视频无视频流')
    v_tb = vs['time_base']

    ainctx = None
    ai = -1
    a_tb = (1, 44100)
    if asrc:
        ainctx = open_in(asrc)
        ai, as_ = first_stream_of(ainctx, AVMEDIA_TYPE_AUDIO)
        if ai >= 0:
            a_tb = as_['time_base']

    octx = c_void_p()
    check(avformat_alloc_output_context2(ctypes.byref(octx), None, b'mp4', out_path.encode()), 'alloc_out')
    ov = avformat_new_stream(octx, None)
    check(avcodec_parameters_copy(u64(ov, 16), vs['codecpar']), 'copy v params')
    set_i32(ov, 32, v_tb[0])
    set_i32(ov, 36, v_tb[1])
    oa = None
    if ai >= 0:
        astreams = fmt_ctx_info(ainctx)
        oa = avformat_new_stream(octx, None)
        check(avcodec_parameters_copy(u64(oa, 16), astreams[ai]['codecpar']), 'copy a params')
        set_i32(oa, 32, a_tb[0])
        set_i32(oa, 36, a_tb[1])

    opts = c_void_p()
    av_dict_set(ctypes.byref(opts), b'movflags', b'+faststart', 0)
    pb = c_void_p()
    check(avio_open(ctypes.byref(pb), out_path.encode(), 2), 'avio_open')
    ctypes.memmove(addr_of(octx) + 32, ctypes.byref(c_void_p(pb.value)), 8)
    check(avformat_write_header(octx, ctypes.byref(opts)), 'write_header')
    av_dict_free(ctypes.byref(opts))
    ost = fmt_ctx_info(octx)
    out_v_tb = ost[0]['time_base']
    out_a_tb = ost[1]['time_base'] if len(ost) > 1 else a_tb
    log('OUT tb video=%s audio=%s' % (out_v_tb, out_a_tb))

    vp = av_packet_alloc()
    ap = av_packet_alloc()
    have_v = have_a = False
    eof_v = (ai < 0)
    eof_a = (ai < 0)
    nv = na = 0

    def read_v():
        nonlocal have_v, eof_v
        while True:
            r = av_read_frame(vin, vp)
            if r < 0:
                eof_v = True
                return
            if packet_info(vp)['stream_index'] == vi:
                have_v = True
                return
            av_packet_unref(vp)

    def read_a():
        nonlocal have_a, eof_a
        while True:
            r = av_read_frame(ainctx, ap)
            if r < 0:
                eof_a = True
                return
            if packet_info(ap)['stream_index'] == ai:
                have_a = True
                return
            av_packet_unref(ap)

    while not eof_v or have_v:
        if not have_v and not eof_v:
            read_v()
        if not have_a and not eof_a:
            read_a()
        if not have_v:
            break                       # 视频结束即收尾，丢弃多余音频（等效 -shortest）
        if have_a:
            pv = packet_info(vp)
            pa = packet_info(ap)
            take_video = compare_ts(pv['dts'] if pv['dts'] != -9223372036854775808 else pv['pts'], v_tb,
                                    pa['dts'] if pa['dts'] != -9223372036854775808 else pa['pts'], a_tb) <= 0
        else:
            take_video = True
        if take_video:
            rescale(vp, v_tb, out_v_tb)
            set_i32(vp, 36, 0)
            av_interleaved_write_frame(octx, vp)
            av_packet_unref(vp)
            have_v = False
            nv += 1
        else:
            rescale(ap, a_tb, out_a_tb)
            set_i32(ap, 36, 1)
            av_interleaved_write_frame(octx, ap)
            av_packet_unref(ap)
            have_a = False
            na += 1

    av_write_trailer(octx)
    avio_closep(ctypes.byref(pb))
    avformat_close_input(ctypes.byref(vin))
    if ainctx is not None:
        avformat_close_input(ctypes.byref(ainctx))
    log('  阶段2 完成: 视频 %d 包 / 音频 %d 包' % (nv, na))


def main():
    out_path, asrc, W, H, fps, crf, preset, quiet, pix = parse()
    log = (lambda *a: None) if quiet else (lambda *a: (sys.stderr.write(' '.join(str(x) for x in a) + '\n'), sys.stderr.flush()))

    if W % 2 or H % 2:
        raise SystemExit('H.264 需要偶数宽高，收到 %dx%d' % (W, H))

    t0 = time.time()
    tmp = out_path + '.v.mp4'
    n = encode_video(tmp, W, H, fps, crf, preset, log, pix)
    if n == 0:
        os.remove(tmp)
        raise SystemExit('没有读到任何帧（stdin 为空或帧尺寸不符）')

    if asrc:
        remux(tmp, asrc, out_path, log)
        try:
            os.remove(tmp)
        except OSError:
            pass
        fix_audio_channelcount(out_path)
    else:
        os.replace(tmp, out_path)

    st = os.path.getsize(out_path)
    log('DONE %s %.1fMB %.1fs' % (out_path, st / 1048576, time.time() - t0))



if __name__ == '__main__':
    main()
