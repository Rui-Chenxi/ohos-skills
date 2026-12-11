#!/usr/bin/env python3
"""转码：任意片源 -> H.264 High + yuv420p + AAC MP4（PowerPoint / Office / WPS / 手机全兼容）。

纯进程内 FFmpeg 7 API（ctypes），不依赖 ffmpeg 可执行文件。
用途：HEVC/H.265（hvc1）插进 PPT 不播、或分辨率/帧率不被识别时的通用化处理。
画质默认近无损（crf 18 + preset medium），音轨原样 packet copy 不重编码。

用法: python3 tc_h264.py <输入> <输出.mp4> [crf=18] [preset=medium] [limit帧=0]
"""
import ctypes, os, sys, time, json
from ff import *

AVMEDIA_TYPE_VIDEO = 0
AVMEDIA_TYPE_AUDIO = 1
SEEK_CHILDREN = 2
EOF_STREAM = -541478725
EAGAIN = -11

def msg(*a):
    print(*a, flush=True)

def open_src(path):
    ctx = c_void_p()
    check(avformat_open_input(ctypes.byref(ctx), path.encode(), None, None), 'open_input')
    check(avformat_find_stream_info(ctx, None), 'find_stream_info')
    return ctx

def copy_planes(dst_frame, src_frame, width, height):
    fi_s = frame_info(src_frame)
    fi_d = frame_info(dst_frame)
    w, h = width, height
    ch = [ (w, h), ((w + 1) // 2, (h + 1) // 2), ((w + 1) // 2, (h + 1) // 2) ]
    for p in range(3):
        pw, ph = ch[p]
        for y in range(ph):
            ctypes.memmove(fi_d['data'][p] + y * fi_d['linesize'][p],
                           fi_s['data'][p] + y * fi_s['linesize'][p], pw)

def main():
    src, dst = sys.argv[1], sys.argv[2]
    crf = sys.argv[3] if len(sys.argv) > 3 else '18'
    preset = sys.argv[4] if len(sys.argv) > 4 else 'medium'
    limit = int(sys.argv[5]) if len(sys.argv) > 5 else 0

    inctx = open_src(src)
    streams = fmt_ctx_info(inctx)
    v_idx = a_idx = -1
    for i, s in enumerate(streams):
        ci = codecpar_info(s['codecpar'])
        msg('stream %d: type=%d codec_id=%d %dx%d fmt=%d ch=%d sr=%d tb=%s' % (i, ci['codec_type'], ci['codec_id'], ci['width'], ci['height'], ci['format'], ci['channels'], ci['sample_rate'], s['time_base']))
        if ci['codec_type'] == AVMEDIA_TYPE_VIDEO and v_idx < 0: v_idx = i
        if ci['codec_type'] == AVMEDIA_TYPE_AUDIO and a_idx < 0: a_idx = i
    vcp = codecpar_info(streams[v_idx]['codecpar'])
    vtb = streams[v_idx]['time_base']
    W, H = vcp['width'], vcp['height']

    # 真实帧率：nb_frames / (stream.duration × tb)。写死 30 会让 20fps 片源出现帧间隔抖动
    S = streams[v_idx]['stream']
    dur_ticks = struct.unpack('<q', ctypes.string_at(addr_of(S) + 48, 8))[0]
    nb_frames = struct.unpack('<q', ctypes.string_at(addr_of(S) + 56, 8))[0]
    secs = dur_ticks * vtb[0] / vtb[1] if dur_ticks > 0 else 0
    FPS = round(nb_frames / secs) if (nb_frames > 0 and secs > 0) else 30
    msg('source fps=%d (%d frames / %.2fs)' % (FPS, nb_frames, secs))

    # --- 解码器 ---
    dec_codec = avcodec_find_decoder(vcp['codec_id'])
    dec = avcodec_alloc_context3(dec_codec)
    check(avcodec_parameters_to_context(dec, streams[v_idx]['codecpar']), 'dec params')
    check(avcodec_open2(dec, dec_codec, None), 'dec open')

    # --- 编码器 libx264 ---
    enc_codec = avcodec_find_encoder_by_name(b'libx264')
    if not enc_codec: raise SystemExit('libx264 not available')
    enc = avcodec_alloc_context3(enc_codec)
    # 字段：time_base@84, width@112, height@116, pix_fmt@136（实测偏移）
    ctypes.memmove(enc + 84, ctypes.byref(ctypes.c_int(1)), 4)
    ctypes.memmove(enc + 88, ctypes.byref(ctypes.c_int(FPS)), 4)
    ctypes.memmove(enc + 112, ctypes.byref(ctypes.c_int(W)), 4)
    ctypes.memmove(enc + 116, ctypes.byref(ctypes.c_int(H)), 4)
    ctypes.memmove(enc + 136, ctypes.byref(ctypes.c_int(0)), 4)  # yuv420p
    for k, v in ((b'colorspace', b'bt709'), (b'color_primaries', b'bt709'), (b'color_trc', b'bt709'), (b'color_range', b'tv')):
        r = av_opt_set(enc, k, v, 0)
        if r < 0: msg('warn opt', k, err(r))
    eopts = c_void_p()
    av_dict_set(ctypes.byref(eopts), b'preset', preset.encode(), 0)
    av_dict_set(ctypes.byref(eopts), b'crf', str(crf).encode(), 0)
    chk = avcodec_parameters_alloc()
    check(avcodec_parameters_from_context(chk, enc), 'check params')
    ci = codecpar_info(chk)
    msg('encoder will be %dx%d fmt=%d profile=%d tb=(1,%d)' % (ci['width'], ci['height'], ci['format'], ci['profile'], FPS))
    check(avcodec_open2(enc, enc_codec, ctypes.byref(eopts)), 'enc open')
    av_dict_free(ctypes.byref(eopts))
    check(avcodec_parameters_from_context(chk, enc), 'enc params')
    enc_time_base = (i32(enc, 84), i32(enc, 88))
    msg('encoder time_base after open: %s' % (enc_time_base,))

    # --- 输出 ---
    octx = c_void_p()
    check(avformat_alloc_output_context2(ctypes.byref(octx), None, b'mp4', dst.encode()), 'alloc_out')
    ov = avformat_new_stream(octx, None)
    check(avcodec_parameters_from_context(u64(ov, 16), chk) if False else avcodec_parameters_copy(u64(ov, 16), chk), 'out v params')
    ctypes.memmove(ov + 32, ctypes.byref(ctypes.c_int(1)), 4)
    ctypes.memmove(ov + 36, ctypes.byref(ctypes.c_int(FPS)), 4)
    a_stream = None; out_a_idx = -1
    if a_idx >= 0:
        a_stream = avformat_new_stream(octx, None)
        check(avcodec_parameters_copy(u64(a_stream, 16), streams[a_idx]['codecpar']), 'out a params')
        atb = streams[a_idx]['time_base']
        ctypes.memmove(a_stream + 32, ctypes.byref(ctypes.c_int(atb[0])), 4)
        ctypes.memmove(a_stream + 36, ctypes.byref(ctypes.c_int(atb[1])), 4)
        out_a_idx = 1

    opts = c_void_p()
    av_dict_set(ctypes.byref(opts), b'movflags', b'+faststart', 0)
    pb = c_void_p()
    check(avio_open(ctypes.byref(pb), dst.encode(), 2), 'avio_open')  # AVIO_FLAG_WRITE
    # 关键：把 AVIOContext 挂到 AVFormatContext->pb（偏移 32）
    ctypes.memmove(addr_of(octx) + 32, ctypes.byref(ctypes.c_void_p(pb.value)), 8)
    check(avformat_write_header(octx, ctypes.byref(opts)), 'write_header')
    av_dict_free(ctypes.byref(opts))
    ost = fmt_ctx_info(octx)
    out_v_tb = ost[0]['time_base']
    out_a_tb = ost[1]['time_base'] if len(ost) > 1 else (1, 44100)
    msg('out tb video=%s audio=%s' % (out_v_tb, out_a_tb))

    # --- 转码循环 ---
    pkt = av_packet_alloc(); frm = av_frame_alloc(); efrm = av_frame_alloc(); epkt = av_packet_alloc()
    ctypes.memmove(efrm + 104, ctypes.byref(ctypes.c_int(W)), 4)
    ctypes.memmove(efrm + 108, ctypes.byref(ctypes.c_int(H)), 4)
    ctypes.memmove(efrm + 116, ctypes.byref(ctypes.c_int(0)), 4)
    check(av_frame_get_buffer(efrm, 32), 'frame buffer')

    t0 = time.time(); nfr = 0; nout = 0; naud = 0
    def drain_encoder(flush=False):
        nonlocal nout
        while True:
            r = avcodec_receive_packet(enc, epkt)
            if r == EAGAIN or r == EOF_STREAM: break
            check(r, 'receive_packet(enc)')
            if i32(addr_of(epkt) + 64, 0) == 0:
                ctypes.memmove(addr_of(epkt) + 64, ctypes.byref(ctypes.c_int64(1)), 8)
            rescale(epkt, enc_time_base, out_v_tb)
            if nout < 5:
                pi = packet_info(epkt)
                msg('  vpkt pts=%d dts=%d dur=%d size=%d' % (pi['pts'], pi['dts'], pi['duration'], pi['size']))
            av_interleaved_write_frame(octx, epkt)
            av_packet_unref(epkt)
            nout += 1

    while True:
        r = av_read_frame(inctx, pkt)
        if r < 0: break
        pi = packet_info(pkt)
        if pi['stream_index'] == v_idx:
            check(avcodec_send_packet(dec, pkt), 'send_packet(dec)')
            av_packet_unref(pkt)
            while True:
                r2 = avcodec_receive_frame(dec, frm)
                if r2 == EAGAIN or r2 == EOF_STREAM: break
                check(r2, 'receive_frame(dec)')
                fi = frame_info(frm)
                copy_planes(efrm, frm, W, H)
                pts_val = struct.unpack('<q', ctypes.string_at(addr_of(frm) + 136, 8))[0]
                efrm_pts = int(round(pts_val * FPS * vtb[0] / vtb[1]))
                ctypes.memmove(efrm + 136, ctypes.byref(ctypes.c_int64(efrm_pts)), 8)
                check(avcodec_send_frame(enc, efrm), 'send_frame(enc)')
                av_frame_unref(frm)
                nfr += 1
                drain_encoder()
                if nfr % 300 == 0:
                    el = time.time() - t0
                    msg('  frame %d  %.1f fps  out %d pkts' % (nfr, nfr / el, nout))
                if limit and nfr >= limit: break
            if limit and nfr >= limit: break
        else:
            if a_idx >= 0 and pi['stream_index'] == a_idx:
                rescale(pkt, streams[a_idx]['time_base'], out_a_tb)
                ctypes.memmove(addr_of(pkt) + 36, ctypes.byref(ctypes.c_int(out_a_idx)), 4)
                av_interleaved_write_frame(octx, pkt)
                naud += 1
            av_packet_unref(pkt)
        if limit and nfr >= limit: break

    # 冲干净解码器（末尾残留帧）
    check(avcodec_send_packet(dec, None), 'flush dec')
    while True:
        r2 = avcodec_receive_frame(dec, frm)
        if r2 == EAGAIN or r2 == EOF_STREAM: break
        check(r2, 'receive_frame(flush)')
        copy_planes(efrm, frm, W, H)
        pts_val = struct.unpack('<q', ctypes.string_at(addr_of(frm) + 136, 8))[0]
        efrm_pts = int(round(pts_val * FPS * vtb[0] / vtb[1]))
        ctypes.memmove(efrm + 136, ctypes.byref(ctypes.c_int64(efrm_pts)), 8)
        check(avcodec_send_frame(enc, efrm), 'send_frame(flush)')
        av_frame_unref(frm)
        nfr += 1
        drain_encoder()
    check(avcodec_send_frame(enc, None), 'flush enc')
    drain_encoder(True)
    av_write_trailer(octx)
    avio_closep(ctypes.byref(pb))
    avformat_close_input(ctypes.byref(inctx))
    fix_audio_channelcount(dst)
    msg('DONE frames=%d video_pkts=%d audio_pkts=%d in %.1fs' % (nfr, nout, naud, time.time() - t0))


def fix_audio_channelcount(path):
    """mov muxer 把 mp4a channelcount 写成 1（ASC 里是 2），这里按 ASC 修正。"""
    with open(path, 'r+b') as f:
        head = f.read(262144)
        i = head.find(b'mp4a')
        if i < 0: return
        pos = i + 4 + 16          # 跳过 box 头 + 8 字节 SampleEntry 头 + 8 字节保留
        cur = head[pos:pos + 2]
        if cur == b'\x00\x01':
            f.seek(pos); f.write(b'\x00\x02')
            msg('  patched mp4a channelcount 1 -> 2')

if __name__ == '__main__':
    main()
