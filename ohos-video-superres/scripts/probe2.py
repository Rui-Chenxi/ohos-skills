#!/usr/bin/env python3
"""片源探测：输出可直接喂给超分/转码脚本的 JSON。

替代已失效的 probe.sh（它依赖 ffprobe 可执行文件）。进程内调 libavformat。

用法: python3 probe2.py <视频>          → 单行 JSON

fps 由 nb_frames / (stream.duration × time_base) 反算（比 r_frame_rate 偏移更可靠）；
nb_frames 缺失时退回解码前若干帧、按 pts 差值标定。
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff import *

avcodec_get_name = getattr(avcodec, 'avcodec_get_name')
avcodec_get_name.restype = c_char_p
avcodec_get_name.argtypes = [c_int]

av_get_pix_fmt_name = getattr(avutil, 'av_get_pix_fmt_name')
av_get_pix_fmt_name.restype = c_char_p
av_get_pix_fmt_name.argtypes = [c_int]

CH_LAYOUT = {1: 'mono', 3: 'stereo', 4: 'mono', 7: '2.1', 51: '5.1'}


def name(cid):
    return avcodec_get_name(cid).decode() if avcodec_get_name(cid) else str(cid)


def pixname(fm):
    return av_get_pix_fmt_name(fm).decode() if av_get_pix_fmt_name(fm) else str(fm)


def calibrate_fps(ctx, v_idx, tb):
    """解码前若干帧，按 pts 差值标定帧率（nb_frames 缺失时的兜底）"""
    streams = fmt_ctx_info(ctx)
    ci = codecpar_info(streams[v_idx]['codecpar'])
    dec = avcodec_alloc_context3(avcodec_find_decoder(ci['codec_id']))
    check(avcodec_parameters_to_context(dec, streams[v_idx]['codecpar']), 'dec params')
    check(avcodec_open2(dec, avcodec_find_decoder(ci['codec_id']), None), 'dec open')
    pkt = av_packet_alloc()
    frm = av_frame_alloc()
    pts_list = []
    while len(pts_list) < 12:
        r = av_read_frame(ctx, pkt)
        if r < 0:
            break
        if packet_info(pkt)['stream_index'] == v_idx:
            avcodec_send_packet(dec, pkt)
            av_packet_unref(pkt)
            while True:
                r2 = avcodec_receive_frame(dec, frm)
                if r2 == EAGAIN or r2 == AVERROR_EOF:
                    break
                pts_list.append(frame_info(frm)['pts'])
                av_frame_unref(frm)
                if len(pts_list) >= 12:
                    break
        else:
            av_packet_unref(pkt)
    deltas = sorted(b - a for a, b in zip(pts_list, pts_list[1:]) if b > a)
    if not deltas:
        return 0
    d = deltas[len(deltas) // 2]
    return round(tb[1] / (tb[0] * d), 3) if d else 0


def main():
    path = sys.argv[1]
    ctx = c_void_p()
    check(avformat_open_input(ctypes.byref(ctx), path.encode(), None, None), 'open_input')
    check(avformat_find_stream_info(ctx, None), 'find_stream_info')
    streams = fmt_ctx_info(ctx)

    v_idx = a_idx = -1
    v = a = None
    for i, s in enumerate(streams):
        ci = codecpar_info(s['codecpar'])
        if ci['codec_type'] == AVMEDIA_TYPE_VIDEO and v_idx < 0:
            v_idx, v = i, s
        elif ci['codec_type'] == AVMEDIA_TYPE_AUDIO and a_idx < 0:
            a_idx, a = i, s
    if v_idx < 0:
        raise SystemExit('no video stream')

    vci = codecpar_info(v['codecpar'])
    tb = v['time_base']
    S = v['stream']
    dur_ticks = struct.unpack('<q', ctypes.string_at(addr_of(S) + 48, 8))[0]
    nb = struct.unpack('<q', ctypes.string_at(addr_of(S) + 56, 8))[0]
    duration = dur_ticks * tb[0] / tb[1] if dur_ticks > 0 else 0
    fps = round(nb / duration, 3) if (nb > 0 and duration > 0) else 0
    if not fps:
        fps = calibrate_fps(ctx, v_idx, tb)
    if not nb and duration:
        nb = int(round(duration * fps))

    W, H = vci['width'], vci['height']
    out = {
        'file': os.path.basename(path), 'path': path,
        'sizeMB': round(os.path.getsize(path) / 1048576, 1),
        'W': W, 'H': H, 'fps': fps, 'frames': nb, 'duration': round(duration, 2),
        'codec': name(vci['codec_id']), 'pix_fmt': pixname(vci['format']),
        'profile': vci['profile'], 'level': vci['level'],
        'audio': None,
        'out2x': '%dx%d' % (W * 2, H * 2), 'out4x': '%dx%d' % (W * 4, H * 4),
    }
    if a_idx >= 0:
        aci = codecpar_info(a['codecpar'])
        out['audio'] = {'codec': name(aci['codec_id']), 'channels': aci['channels'],
                        'layout': CH_LAYOUT.get(aci['ch_mask'], str(aci['ch_mask'])),
                        'sample_rate': aci['sample_rate']}
    avformat_close_input(ctypes.byref(ctx))
    print(json.dumps(out, ensure_ascii=False))



if __name__ == '__main__':
    main()
