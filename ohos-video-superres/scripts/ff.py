"""FFmpeg 7 C API 的 ctypes 绑定层。

背景：2026-12-08 起本机只允许执行应用 bundle 内路径的程序，外置 ffmpeg/ffprobe
二进制一律 EPERM(rc=126)。因此所有视频管线改为在进程内 ctypes 调用 FFmpeg 7
动态库（av.libs），不依赖任何可执行文件。

库目录可用环境变量 FF_LIBS 覆盖，默认 /storage/Users/currentUser/av_try/av.libs
"""
import ctypes, os, struct, sys

LIBDIR = os.environ.get('FF_LIBS') or '/storage/Users/currentUser/av_try/av.libs'


def _load(prefix):
    if not os.path.isdir(LIBDIR):
        raise SystemExit('lib dir not found: %s (run precheck.sh)' % LIBDIR)
    for f in sorted(os.listdir(LIBDIR)):
        if f.startswith(prefix) and '.so' in f and not f.endswith('.s'):
            return ctypes.CDLL(os.path.join(LIBDIR, f), mode=ctypes.RTLD_GLOBAL)
    raise SystemExit('lib not found: ' + prefix)


avutil = _load('libavutil-')
avcodec = _load('libavcodec-')
avformat = _load('libavformat-')
swscale = _load('libswscale-')
swresample = _load('libswresample-')

c_void_p = ctypes.c_void_p
c_int = ctypes.c_int
c_char_p = ctypes.c_char_p
c_int64 = ctypes.c_int64
P = ctypes.POINTER


def bind(lib, name, restype, argtypes):
    f = getattr(lib, name)
    f.restype = restype
    f.argtypes = argtypes
    return f


# ---- avutil ----
av_dict_set = bind(avutil, 'av_dict_set', c_int, [c_void_p, c_char_p, c_char_p, c_int])
av_dict_free = bind(avutil, 'av_dict_free', None, [c_void_p])
av_strerror = bind(avutil, 'av_strerror', c_int, [c_int, c_char_p, ctypes.c_size_t])
av_frame_alloc = bind(avutil, 'av_frame_alloc', c_void_p, [])
av_frame_free = bind(avutil, 'av_frame_free', None, [P(c_void_p)])
av_frame_unref = bind(avutil, 'av_frame_unref', None, [c_void_p])
av_frame_get_buffer = bind(avutil, 'av_frame_get_buffer', c_int, [c_void_p, c_int])
av_opt_set = bind(avutil, 'av_opt_set', c_int, [c_void_p, c_char_p, c_char_p, c_int])
av_opt_set_int = bind(avutil, 'av_opt_set_int', c_int, [c_void_p, c_char_p, c_int64, c_int])

# ---- avformat ----
avformat_open_input = bind(avformat, 'avformat_open_input', c_int, [P(c_void_p), c_char_p, c_void_p, c_void_p])
avformat_find_stream_info = bind(avformat, 'avformat_find_stream_info', c_int, [c_void_p, c_void_p])
avformat_close_input = bind(avformat, 'avformat_close_input', None, [P(c_void_p)])
av_find_best_stream = bind(avformat, 'av_find_best_stream', c_int, [c_void_p, c_int, c_int, c_int, c_void_p, c_int])
av_read_frame = bind(avformat, 'av_read_frame', c_int, [c_void_p, c_void_p])
avformat_alloc_output_context2 = bind(avformat, 'avformat_alloc_output_context2', c_int,
                                     [P(c_void_p), c_void_p, c_char_p, c_char_p])
avformat_new_stream = bind(avformat, 'avformat_new_stream', c_void_p, [c_void_p, c_void_p])
avformat_write_header = bind(avformat, 'avformat_write_header', c_int, [c_void_p, c_void_p])
av_interleaved_write_frame = bind(avformat, 'av_interleaved_write_frame', c_int, [c_void_p, c_void_p])
av_write_trailer = bind(avformat, 'av_write_trailer', c_int, [c_void_p])
avio_open = bind(avformat, 'avio_open', c_int, [P(c_void_p), c_char_p, c_int])
avio_closep = bind(avformat, 'avio_closep', c_int, [P(c_void_p)])

# ---- avcodec ----
avcodec_find_decoder = bind(avcodec, 'avcodec_find_decoder', c_void_p, [c_int])
avcodec_find_encoder_by_name = bind(avcodec, 'avcodec_find_encoder_by_name', c_void_p, [c_char_p])
avcodec_alloc_context3 = bind(avcodec, 'avcodec_alloc_context3', c_void_p, [c_void_p])
avcodec_free_context = bind(avcodec, 'avcodec_free_context', None, [P(c_void_p)])
avcodec_parameters_to_context = bind(avcodec, 'avcodec_parameters_to_context', c_int, [c_void_p, c_void_p])
avcodec_parameters_from_context = bind(avcodec, 'avcodec_parameters_from_context', c_int, [c_void_p, c_void_p])
avcodec_parameters_alloc = bind(avcodec, 'avcodec_parameters_alloc', c_void_p, [])
avcodec_parameters_free = bind(avcodec, 'avcodec_parameters_free', None, [P(c_void_p)])
avcodec_parameters_copy = bind(avcodec, 'avcodec_parameters_copy', c_int, [c_void_p, c_void_p])
avcodec_open2 = bind(avcodec, 'avcodec_open2', c_int, [c_void_p, c_void_p, c_void_p])
avcodec_send_packet = bind(avcodec, 'avcodec_send_packet', c_int, [c_void_p, c_void_p])
avcodec_receive_frame = bind(avcodec, 'avcodec_receive_frame', c_int, [c_void_p, c_void_p])
avcodec_send_frame = bind(avcodec, 'avcodec_send_frame', c_int, [c_void_p, c_void_p])
avcodec_receive_packet = bind(avcodec, 'avcodec_receive_packet', c_int, [c_void_p, c_void_p])
av_packet_alloc = bind(avcodec, 'av_packet_alloc', c_void_p, [])
av_packet_free = bind(avcodec, 'av_packet_free', None, [P(c_void_p)])
av_packet_unref = bind(avcodec, 'av_packet_unref', None, [c_void_p])

# ---- swscale ----
sws_getContext = bind(swscale, 'sws_getContext', c_void_p,
                      [c_int, c_int, c_int, c_int, c_int, c_int, c_int, c_void_p, c_void_p, c_void_p])
sws_scale = bind(swscale, 'sws_scale', c_int,
                 [c_void_p, P(c_void_p), P(c_int), c_int, c_int, P(c_void_p), P(c_int)])
sws_freeContext = bind(swscale, 'sws_freeContext', None, [c_void_p])


class AVRational(ctypes.Structure):
    _fields_ = [('num', c_int), ('den', c_int)]


av_packet_rescale_ts = bind(avcodec, 'av_packet_rescale_ts', None, [c_void_p, AVRational, AVRational])


def rescale(pkt, src_tb, dst_tb):
    av_packet_rescale_ts(pkt, AVRational(src_tb[0], src_tb[1]), AVRational(dst_tb[0], dst_tb[1]))


AVERROR_EOF = -541478725
EAGAIN = -11
SWS_BICUBIC = 4
SWS_FAST_BILINEAR = 1
AV_PIX_FMT_YUV420P = 0
AVMEDIA_TYPE_VIDEO = 0
AVMEDIA_TYPE_AUDIO = 1


class Err(Exception):
    pass


def err(code):
    b = ctypes.create_string_buffer(256)
    av_strerror(code, b, 256)
    return '%d: %s' % (code, b.value.decode('utf8', 'ignore'))


def check(code, what):
    if code < 0:
        raise Err('%s failed -> %s' % (what, err(code)))


# ---- 结构读取（FFmpeg 6/7 布局，实测偏移） ----
def addr_of(x):
    return x.value if isinstance(x, ctypes.c_void_p) else int(x)


def u64(a, off):
    return struct.unpack('<Q', ctypes.string_at(addr_of(a) + off, 8))[0]


def i32(a, off):
    return struct.unpack('<i', ctypes.string_at(addr_of(a) + off, 4))[0]


def set_i32(a, off, v):
    ctypes.memmove(addr_of(a) + off, ctypes.byref(c_int(v)), 4)


def set_i64(a, off, v):
    ctypes.memmove(addr_of(a) + off, ctypes.byref(c_int64(v)), 8)


def ptrs(addr):
    return ctypes.cast(addr, P(c_void_p))


def fmt_ctx_info(ctx):
    base = addr_of(ctx)
    nb = struct.unpack('<I', ctypes.string_at(base + 44, 4))[0]
    streams = u64(base, 48)
    arr = ctypes.cast(streams, P(c_void_p))
    out = []
    for i in range(nb):
        s = arr[i]
        out.append({'stream': s, 'codecpar': u64(s, 16),
                    'time_base': struct.unpack('<ii', ctypes.string_at(s + 32, 8))})
    return out


def codecpar_info(cp):
    cp = addr_of(cp)
    return {
        'codec_type': i32(cp, 0), 'codec_id': i32(cp, 4),
        'extradata': u64(cp, 16), 'extradata_size': i32(cp, 24),
        'format': i32(cp, 44), 'bit_rate': struct.unpack('<q', ctypes.string_at(cp + 48, 8))[0],
        'profile': i32(cp, 64), 'level': i32(cp, 68),
        'width': i32(cp, 72), 'height': i32(cp, 76),
        # FFmpeg 7：audio 段是 AVChannelLayout(order@128, nb_channels@132, mask@136)
        # 后接 sample_rate@152 / block_align@156 / frame_size@160
        'ch_order': i32(cp, 128), 'channels': i32(cp, 132),
        'ch_mask': i32(cp, 136), 'sample_rate': i32(cp, 152),
        'block_align': i32(cp, 156), 'frame_size': i32(cp, 160),
        'channel_layout': struct.unpack('<Q', ctypes.string_at(cp + 136, 8))[0],
    }


def frame_info(f):
    fa = addr_of(f)
    data = list(ctypes.cast(fa, P(c_void_p))[:8])
    linesize = list(ctypes.cast(fa + 64, P(c_int))[:8])
    return {'data': data, 'linesize': linesize, 'width': i32(f, 104), 'height': i32(f, 108),
            'nb_samples': i32(f, 112), 'format': i32(f, 116), 'pts': struct.unpack('<q', ctypes.string_at(fa + 136, 8))[0]}


def frame_arrays(fi):
    """frame_info() 的 data/linesize 转成 sws_scale 需要的 ctypes 数组"""
    return (c_void_p * 8)(*fi['data']), (c_int * 8)(*fi['linesize'])


def packet_info(p):
    p = addr_of(p)
    return {'pts': struct.unpack('<q', ctypes.string_at(p + 8, 8))[0],
            'dts': struct.unpack('<q', ctypes.string_at(p + 16, 8))[0],
            'data': u64(p, 24), 'size': i32(p, 32), 'stream_index': i32(p, 36),
            'flags': i32(p, 40),
            'duration': struct.unpack('<q', ctypes.string_at(p + 64, 8))[0]}
