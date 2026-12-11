#!/usr/bin/env python3
"""通过 hdc shell 域往设备推文件（base64 分块，无需 sftp / hdc file send）。

用法:
  python3 hdc_put.py /本地/文件 /目标/路径 [--port 39887] [--chunk 8192] [--mode 644]

原理:
  应用沙箱读本地文件 → base64 → 分块发 `printf %s '<b64>' | base64 -d >> dst`
  → 最后 `wc -c` 回读校验。

限制:
  * 每次往返有开销，>1 MB 会明显慢；大文件走 Download/ 让用户自拷。
  * 目标目录必须在 shell 域可写（U 盘 / Download / /data/service 部分路径）。
"""
import base64
import os
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hdc_shell import Hdc, PORT  # noqa: E402


def put(h, src, dst, chunk=8192, mode=None):
    size = os.path.getsize(src)
    d = os.path.dirname(dst) or "/"
    cmds = [
        "mkdir -p %s 2>/dev/null; : > %s" % (shlex.quote(d), shlex.quote(dst)),
    ]
    for c in cmds:
        h.shell(c, timeout=5.0)

    sent = 0
    with open(src, "rb") as f:
        while True:
            blk = f.read(chunk)
            if not blk:
                break
            b64 = base64.b64encode(blk).decode()
            h.shell("printf %%s '%s' | base64 -d >> %s" % (b64, shlex.quote(dst)),
                    timeout=10.0)
            sent += len(blk)
            sys.stderr.write("\r%6.2f%%  %d/%d" % (sent * 100.0 / max(size, 1), sent, size))
            sys.stderr.flush()
    sys.stderr.write("\n")

    if mode:
        h.shell("chmod %s %s" % (mode, shlex.quote(dst)), timeout=5.0)
    got = h.shell("wc -c < %s" % shlex.quote(dst), timeout=5.0).strip()
    try:
        n = int(got.split()[0])
    except (ValueError, IndexError):
        n = -1
    return n == size, n


def main():
    args = [a for a in sys.argv[1:]]
    port, chunk, mode, pos = PORT, 8192, None, []
    i = 0
    while i < len(args):
        if args[i] == "--port":
            port = int(args[i + 1]); i += 2
        elif args[i] == "--chunk":
            chunk = int(args[i + 1]); i += 2
        elif args[i] == "--mode":
            mode = args[i + 1]; i += 2
        else:
            pos.append(args[i]); i += 1
    if len(pos) != 2:
        print(__doc__)
        return 2

    h = Hdc(port).connect()
    try:
        ok, msg = h.auth()
        if not ok:
            sys.stderr.write("[auth failed] %s\n" % msg)
            return 1
        ok, n = put(h, pos[0], pos[1], chunk, mode)
        print("%s %s bytes -> %s" % ("OK" if ok else "MISMATCH", n, pos[1]))
        return 0 if ok else 3
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
