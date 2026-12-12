#!/usr/bin/env python3
"""通过 hdc shell 域往设备推文件。默认走本机 TCP 回环 + shell 域 netcat。

用法:
  python3 hdc_put.py /本地/文件 /目标/路径
  python3 hdc_put.py /本地/文件 /目标/路径 --mode 644
  python3 hdc_put.py /本地/文件 /目标/路径 --base64        # 无 netcat 时回退
  python3 hdc_put.py 源 目标 --port 39887 --host 127.0.0.1
  python3 hdc_put.py 源 目标 --no-progress        # 日志里别留进度条

原理（默认）:
  应用沙箱侧 listen 一个回环端口 → 发 `netcat 127.0.0.1 <port> > 目标` 给 shell 域
  → accept → 流式写 → 结束用 wc -c 回读校验。
  实测 1 GB / 3.5 s（约 290 MB/s），二进制安全，无 base64 膨胀。

原理（--base64 回退）:
  读本地文件 → base64 → 分块 `printf ... | base64 -d >> 目标`。
  8 KB 一块，每块一次往反，>1 MB 就很慢，仅在 shell 域没有 netcat 时用。

限制:
  * 目标目录必须在 shell 域可写（U 盘 / Download / /data/local/tmp 等）。
  * 走网络回环，不经过 hdc 二进制通道，所以不受 hdc 单帧大小限制。
"""
import base64
import os
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hdc_shell import Hdc, PORT  # noqa: E402


def put_b64(h, src, dst, chunk=8192):
    """回退路径：base64 分块，慢但只依赖 shell 的 base64 命令。"""
    size = os.path.getsize(src)
    d = os.path.dirname(dst) or "/"
    h.shell("mkdir -p %s 2>/dev/null; : > %s" % (shlex.quote(d), shlex.quote(dst)), 5.0)
    sent = 0
    with open(src, "rb") as f:
        while True:
            blk = f.read(chunk)
            if not blk:
                break
            b64 = base64.b64encode(blk).decode()
            h.shell("printf %%s '%s' | base64 -d >> %s" % (b64, shlex.quote(dst)), 10.0)
            sent += len(blk)
            if os.isatty(2):
                sys.stderr.write("\r%6.2f%%  %d/%d" % (sent * 100.0 / max(size, 1), sent, size))
                sys.stderr.flush()
    if os.isatty(2):
        sys.stderr.write("\n")
    n = h._size(dst)
    return n == size, n


def main():
    args = sys.argv[1:]
    port, host, mode, force_b64, prog, pos = PORT, "127.0.0.1", None, False, True, []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--port":
            port = int(args[i + 1]); i += 2
        elif a == "--host":
            host = args[i + 1]; i += 2
        elif a in ("--mode", "--chunk"):        # --chunk 仅为兼容旧调用
            if a == "--mode":
                mode = args[i + 1]
            i += 2
        elif a == "--base64":
            force_b64 = True; i += 1
        elif a == "--no-progress":
            prog = False; i += 1
        elif a in ("-h", "--help"):
            print(__doc__); return 2
        else:
            pos.append(a); i += 1
    if len(pos) != 2:
        print(__doc__)
        return 2

    h = Hdc(port, host).connect()
    try:
        ok, msg = h.auth()
        if not ok:
            sys.stderr.write("[auth failed] %s\n" % msg)
            return 1
        use_b64 = force_b64 or not h.has_netcat()
        if use_b64:
            sys.stderr.write("[info] 回退 base64 分块（壳域无 netcat 或指定 --base64）\n")
            ok, n = put_b64(h, pos[0], pos[1])
        else:
            ok, n = h.push_file(pos[0], pos[1], progress=prog)
        if mode and ok:
            h.shell("chmod %s %s" % (mode, shlex.quote(pos[1])), 5.0)
        print("%s %s bytes -> %s" % ("OK" if ok else "MISMATCH", n, pos[1]))
        return 0 if ok else 3
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
