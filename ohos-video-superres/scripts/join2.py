#!/usr/bin/env python3
"""拼接 Real-ESRGAN 分片并回填原片音轨（无 ffmpeg CLI 版）。

替代已失效的 join.sh。分片是同一套编码参数产出的「纯视频 mp4」，所以直接按包
（packet）串接，不重新编码；再交给 pipe_enc.remux 混入原片音轨。

用法: python3 join2.py <分片目录> <原片> <输出.mp4>
"""
import sys, os, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ff import *
import pipe_enc as PE


def concat_shards(shard_dir, tmp_path, log):
    files = sorted(glob.glob(os.path.join(shard_dir, 's_*.mp4')))
    files = [f for f in files if os.path.exists(f + '.done')]
    if not files:
        raise SystemExit('没有已完成的分片（.done）: ' + shard_dir)
    log('分片 %d 个 -> %s' % (len(files), tmp_path))

    # 用第一个分片定参数
    first = PE.open_in(files[0])
    vi, vs = PE.first_stream_of(first, AVMEDIA_TYPE_VIDEO)
    if vi < 0:
        raise SystemExit('分片里没有视频流: ' + files[0])
    v_tb = vs['time_base']

    octx = c_void_p()
    check(avformat_alloc_output_context2(ctypes.byref(octx), None, b'mp4', tmp_path.encode()), 'alloc_out')
    ov = avformat_new_stream(octx, None)
    check(avcodec_parameters_copy(u64(ov, 16), vs['codecpar']), 'copy params')
    avformat_close_input(ctypes.byref(first))   # 参数已拷走，此时才能关输入
    set_i32(ov, 32, v_tb[0])
    set_i32(ov, 36, v_tb[1])
    pb = c_void_p()
    check(avio_open(ctypes.byref(pb), tmp_path.encode(), 2), 'avio_open')
    ctypes.memmove(addr_of(octx) + 32, ctypes.byref(c_void_p(pb.value)), 8)
    check(avformat_write_header(octx, None), 'write_header')

    pkt = av_packet_alloc()
    target = 0          # 下一分片应从此 dts 开始（output tb）
    total = 0
    for f in files:
        ictx = PE.open_in(f)
        svi, svs = PE.first_stream_of(ictx, AVMEDIA_TYPE_VIDEO)
        stb = svs['time_base']
        first_pkt = True
        shift = 0
        end_ts = target
        n = 0
        while True:
            r = av_read_frame(ictx, pkt)
            if r < 0:
                break
            pi = packet_info(pkt)
            if pi['stream_index'] != svi:
                av_packet_unref(pkt)
                continue
            dts = pi['dts'] if pi['dts'] != -9223372036854775808 else pi['pts']
            if first_pkt:
                # 把该分片首帧对齐到 target（output tb），换算回分片 tb
                shift = int(round(target * stb[1] / stb[0] / (v_tb[1] / v_tb[0]))) - dts
                first_pkt = False
            set_i64(pkt, 8, pi['pts'] + shift if pi['pts'] != -9223372036854775808 else -9223372036854775808)
            set_i64(pkt, 16, pi['dts'] + shift if pi['dts'] != -9223372036854775808 else -9223372036854775808)
            rescale(pkt, stb, v_tb)
            set_i32(pkt, 36, 0)
            q = packet_info(pkt)
            av_interleaved_write_frame(octx, pkt)
            if q['dts'] != -9223372036854775808:
                end_ts = q['dts'] + (q['duration'] or 1)
            av_packet_unref(pkt)
            n += 1
        total += n
        target = max(target, end_ts)
        log('  %s: %d 包, 结束于 %.2fs' % (os.path.basename(f), n, target * v_tb[0] / v_tb[1]))
        avformat_close_input(ctypes.byref(ictx))

    av_write_trailer(octx)
    avio_closep(ctypes.byref(pb))
    log('串接完成: %d 包, 时长约 %.1fs' % (total, target * v_tb[0] / v_tb[1]))


def main():
    shard_dir, src, out = sys.argv[1], sys.argv[2], sys.argv[3]
    if not os.path.isdir(shard_dir):
        raise SystemExit('分片目录不存在: ' + shard_dir)
    if not os.path.isfile(src):
        raise SystemExit('原片不存在: ' + src)
    log = lambda *a: (sys.stderr.write(' '.join(str(x) for x in a) + '\n'), sys.stderr.flush())

    tmp = out + '.cat.mp4'
    concat_shards(shard_dir, tmp, log)
    PE.remux(tmp, src, out, lambda *a: None)
    try:
        os.remove(tmp)
    except OSError:
        pass
    PE.fix_audio_channelcount(out)
    log('输出: %s %.1fMB' % (out, os.path.getsize(out) / 1048576))


if __name__ == '__main__':
    main()
