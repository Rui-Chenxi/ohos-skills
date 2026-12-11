#!/usr/bin/env python3
"""成品自检：全片解码一遍，确认零错误，并打印流信息。

用法: python3 decode_all.py <视频>
退出码 0 = 通过；非 0 = 有解码错误。
"""
import ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff import *

avcodec_get_name = getattr(avcodec, 'avcodec_get_name')
avcodec_get_name.restype = c_char_p
avcodec_get_name.argtypes = [c_int]


def main():
    path = sys.argv[1]
    ctx = c_void_p()
    check(avformat_open_input(ctypes.byref(ctx), path.encode(), None, None), 'open')
    check(avformat_find_stream_info(ctx, None), 'info')
    streams = fmt_ctx_info(ctx)

    v_idx = a_idx = -1
    for i, s in enumerate(streams):
        ci = codecpar_info(s['codecpar'])
        if ci['codec_type'] == AVMEDIA_TYPE_VIDEO and v_idx < 0:
            v_idx = i
        elif ci['codec_type'] == AVMEDIA_TYPE_AUDIO and a_idx < 0:
            a_idx = i
    if v_idx < 0:
        raise SystemExit('no video stream')

    vcp = codecpar_info(streams[v_idx]['codecpar'])
    dec_id = avcodec_find_decoder(vcp['codec_id'])
    d = avcodec_alloc_context3(dec_id)
    check(avcodec_parameters_to_context(d, streams[v_idx]['codecpar']), 'params')
    check(avcodec_open2(d, dec_id, None), 'open dec')

    pkt = av_packet_alloc()
    frm = av_frame_alloc()
    n = 0
    t0 = time.time()
    while True:
        r = av_read_frame(ctx, pkt)
        if r < 0:
            break
        if packet_info(pkt)['stream_index'] == v_idx:
            check(avcodec_send_packet(d, pkt), 'send_packet')
            while True:
                r2 = avcodec_receive_frame(d, frm)
                if r2 in (EAGAIN, AVERROR_EOF):
                    break
                check(r2, 'receive_frame')
                n += 1
                av_frame_unref(frm)
        av_packet_unref(pkt)

    avcodec_send_packet(d, None)
    while True:
        r2 = avcodec_receive_frame(d, frm)
        if r2 in (EAGAIN, AVERROR_EOF):
            break
        check(r2, 'receive_frame(flush)')
        n += 1
        av_frame_unref(frm)

    S = streams[v_idx]['stream']
    dur = struct.unpack('<q', ctypes.string_at(addr_of(S) + 48, 8))[0]
    tb = streams[v_idx]['time_base']
    secs = dur * tb[0] / tb[1] if dur > 0 else 0
    print('decoded %d frames in %.1fs, no errors' % (n, time.time() - t0))
    print('video %s %dx%d %dfps   audio %s %dch %dHz   %.1fMB %.2fs' % (
        avcodec_get_name(vcp['codec_id']).decode(), vcp['width'], vcp['height'],
        round(n / secs) if secs else 0,
        avcodec_get_name(codecpar_info(streams[a_idx]['codecpar'])['codec_id']).decode() if a_idx >= 0 else 'none',
        codecpar_info(streams[a_idx]['codecpar'])['channels'] if a_idx >= 0 else 0,
        codecpar_info(streams[a_idx]['codecpar'])['sample_rate'] if a_idx >= 0 else 0,
        os.path.getsize(path) / 1048576, secs))


if __name__ == '__main__':
    main()
