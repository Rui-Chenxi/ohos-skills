#!/usr/bin/env python3
"""一键把 HAP / HSP / APP 装进 shell 域所连的设备。

用法:
  python3 hdc_install_hap.py /本地/app.hap
  python3 hdc_install_hap.py app.hap --no-replace      # 首次安装，不加 -r
  python3 hdc_install_hap.py app.hap -w 300            # bm 等待上限 300 s（最小 180）
  python3 hdc_install_hap.py app.hap --grant           # 装完直接授予权限
  python3 hdc_install_hap.py app.hap --keep            # 装完保留临时文件
  python3 hdc_install_hap.py app.hap --port 39887 --host 192.168.1.20

流程:
  推送 -> /data/local/tmp/hdc_<随6位>.hap（TCP 回环，约 290 MB/s）
  -> wc -c 校验字节数
  -> bm install [-r] -p <远端路径> [-w N] [-g]
  -> rm -f 清理（--keep 则跳过）

退出码:
  0 安装成功   1 认证失败   2 用法/本地文件问题   3 传输字节数不一致   4 bm 安装失败

注意:
  * 装完的确实是设备本机还是 --host 指定的对端，取决于连的哪个 hdcd。
  * bm 安装失败时进程退出码仍可能是 0，判定只看输出里有没有 "successfully"。
  * 目标目录固定用 /data/local/tmp：shell 域可写，bm 也读得到。
"""
import os
import random
import shlex
import string
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hdc_shell import Hdc, PORT  # noqa: E402

USAGE_RC, AUTH_RC, XFER_RC, INSTALL_RC = 2, 1, 3, 4


def human(n):
    if n < 1024:
        return "%d B" % n
    for unit in ("KB", "MB", "GB"):
        n /= 1024.0
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit)


def main():
    try:
        sys.stdout.reconfigure(line_buffering=True)   # 让 stdout/stderr 顺序不乱
    except AttributeError:
        pass
    args = sys.argv[1:]
    port = int(os.environ.get("HDC_PORT", PORT))
    host = "127.0.0.1"
    replace, keep, grant, prog, wait = True, False, False, True, None
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            print(__doc__)
            return USAGE_RC
        elif a == "--port":
            port = int(args[i + 1]); i += 2
        elif a == "--host":
            host = args[i + 1]; i += 2
        elif a == "--no-replace":
            replace = False; i += 1
        elif a == "--keep":
            keep = True; i += 1
        elif a == "--grant":
            grant = True; i += 1
        elif a == "--no-progress":
            prog = False; i += 1
        elif a in ("-w", "--wait"):
            wait = args[i + 1]; i += 2
        else:
            pos.append(a); i += 1

    if len(pos) != 1:
        print(__doc__)
        return USAGE_RC

    src = pos[0]
    if not os.path.isfile(src):
        sys.stderr.write("[error] 本地文件不存在: %s\n" % src)
        return USAGE_RC
    ext = os.path.splitext(src)[1].lower()
    if ext not in (".hap", ".hsp", ".app"):
        sys.stderr.write("[warn] 扩展名 %s 不是 .hap/.hsp/.app，仍按安装包处理\n" % ext)
    size = os.path.getsize(src)
    rname = "/data/local/tmp/hdc_%s%s" % (
        "".join(random.choice(string.ascii_lowercase) for _ in range(6)),
        ext if ext in (".hap", ".hsp", ".app") else ".hap")

    h = Hdc(port, host).connect()
    try:
        ok, msg = h.auth()
        if not ok:
            sys.stderr.write("[auth failed] %s\n" % msg)
            return AUTH_RC

        if not h.shell("command -v bm >/dev/null 2>&1 && echo Y || echo N", 10.0).strip().endswith("Y"):
            sys.stderr.write("[error] shell 域没有 bm，无法安装（非 HarmonyOS 或系统被裁剪）\n")
            return INSTALL_RC

        installed = False
        try:
            # 1) 推包
            sys.stdout.write("[1/3] 推送 %s (%s) -> %s\n" % (
                os.path.basename(src), human(size), rname))
            t0 = time.time()
            ok, n = h.push_file(src, rname, progress=prog)
            if not ok:
                sys.stderr.write("[error] 传输校验失败：本地 %d 字节，远端 %s 字节\n" % (size, n))
                return XFER_RC
            dt = max(time.time() - t0, 1e-6)
            sys.stdout.write("      OK %d 字节  %.2f s  %.1f MB/s\n" % (n, dt, size / dt / 1e6))

            # 2) 装
            cmd = "bm install %s-p %s" % ("-r " if replace else "", shlex.quote(rname))
            if wait:
                cmd += " -w %s" % shlex.quote(str(wait))
            if grant:
                cmd += " -g"
            sys.stdout.write("[2/3] %s\n" % cmd)
            # bm 自报 180~600 s，客户端给足余量
            budget = float(wait or 180) + 90
            out, rc = h.shell(cmd, timeout=budget, want_rc=True)
            for line in out.splitlines():
                if line.strip():
                    sys.stdout.write("      %s\n" % line.strip())
            # bm 安装失败时进程退出码仍可能是 0，只能认输出里的结果词
            low = out.lower()
            installed = "successfully" in low or "install bundle success" in low
            if not installed:
                sys.stderr.write("[error] bm install 失败（远端 rc=%d，原因见上面的 code/error 行）\n" % rc)
                return INSTALL_RC
        finally:
            # 3) 清理：安装成功、失败都删；--keep 例外
            if keep:
                sys.stdout.write("[3/3] 保留 %s\n" % rname)
            else:
                left = h.shell("rm -f %s; test -e %s && echo LEFT || echo GONE"
                               % (shlex.quote(rname), shlex.quote(rname)), 15.0)
                sys.stdout.write("[3/3] 清理 %s  %s\n" % (rname, "GONE" if "GONE" in left else "残留!"))

        sys.stdout.write("%s 安装完成: %s\n" % ("OK" if installed else "FAIL", os.path.basename(src)))
        return 0 if installed else INSTALL_RC
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
