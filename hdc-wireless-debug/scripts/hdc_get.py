#!/usr/bin/env python3
"""从 hdc shell 域往本机拉文件（本机 TCP 回环 + shell 域 netcat）。

用法:
  python3 hdc_get.py /远端/文件 /本地/路径
  python3 hdc_get.py /data/local/tmp/x.bin ./x.bin --port 39887

原理:
  先 `wc -c` 问出远端大小 → 本机 listen 回环端口 → 发
  `netcat 127.0.0.1 <port> < 远端文件` 给 shell 域 → 按**已知长度**收够即停
  （不依赖 netcat 关闭连接，toybox 的 nc 读完文件不会关 socket）。
  先写 .part，长度对上才 rename，避免半截文件。

限制:
  * 需要 shell 域有 netcat（toybox 自带）。没有时直接报错，不走 base64 回退——
    拉大文件用 base64 没有实用价值。
  * 远端必须是普通文件（`wc -c` 对目录会失败）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hdc_shell import Hdc, PORT  # noqa: E402


def main():
    args = sys.argv[1:]
    port, host, prog, pos = PORT, "127.0.0.1", True, []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--port":
            port = int(args[i + 1]); i += 2
        elif a == "--host":
            host = args[i + 1]; i += 2
        elif a == "--no-progress":
            prog = False; i += 1
        elif a in ("-h", "--help"):
            print(__doc__); return 2
        else:
            pos.append(a); i += 1
    if len(pos) != 2:
        print(__doc__)
        return 2

    src, dst = pos
    h = Hdc(port, host).connect()
    try:
        ok, msg = h.auth()
        if not ok:
            sys.stderr.write("[auth failed] %s\n" % msg)
            return 1
        if not h.has_netcat():
            sys.stderr.write("[error] 壳域没有 netcat，无法拉取\n")
            return 4
        d = os.path.dirname(dst)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        ok, n = h.pull_file(src, dst, progress=prog)
        print("%s %s bytes <- %s" % ("OK" if ok else "MISMATCH", n, src))
        return 0 if ok else 3
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
