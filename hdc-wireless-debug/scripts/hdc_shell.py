#!/usr/bin/env python3
"""hdc 无线调试客户端：认证 + 远程 shell（纯 Python，无外部依赖）

已在 HarmonyOS 7 (hdc daemon Ver: 3.2.0f) 实测通过。

用法:
  python3 hdc_shell.py "id"                    # 执行单条命令
  python3 hdc_shell.py -m "ls /storage" "df"   # 同一会话连续执行多条
  python3 hdc_shell.py --port 39887 "mount"    # 指定端口

认证流程（daemon 侧源码 developtools_hdc/master）:
  1) authType=AUTH_NONE(0)  → daemon 回 AUTH_PUBLICKEY(3)，且会话里生成 token
  2) authType=AUTH_PUBLICKEY(3) + buf = hostname + "\\x0c" + PEM(恰 625 字节)
     → daemon 查 /data/service/el1/public/hdc/hdc_keys；不在则弹窗
     → 回 AUTH_SIGNATURE(2) + buf = token
  3) authType=AUTH_SIGNATURE(2) + buf = base64(sig)
     sig = RSA-PSS(SHA512) over token，saltlen=digest
     → 回 AUTH_OK(4)

关键坑:
  * 版本串必须带 "Ver: " 前缀且等于 daemon 版本（否则 E000001 版本太低）
  * buf 里 hostname 与 pubkey 用 \\x0c 分隔，且 pubkey 必须 625 字节（含尾部换行，
    少一个字节 → AlreadyInKnownHosts 长度校验失败 → 每次都会重新弹窗）
  * 签名必须 PSS+SHA512；用 PKCS1v15 或 SHA256 一律 E000010
  * sessionId 每次连接取不同值，重复 sid 会被 daemon 直接断开
"""
import base64
import os
import socket
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hdc import (BANNER, CMD_HANDSHAKE, CMD_TARGET_LIST, CMD_UNITY_EXECUTE,
                 frame, parse_pb, pb)  # noqa: E402

HOME = os.path.expanduser("~")
KEY = os.path.join(HOME, ".harmony", "hdckey")
PUB = KEY + ".pub"
VER = b"Ver: 3.2.0f"          # 必须与 daemon 一致；查: param get const.hdc.version
PORT = 39887                   # 查: param get persist.hdc.port
SEP = b"\x0c"
CMD_OUT = 10


def tlv(tag, val):
    if isinstance(val, bytes):
        val = val.decode()
    return (tag.ljust(16, " ") + str(len(val)).ljust(16, " ") + val).encode()


def _read(s, idle=3.0, maxsize=8 << 20):
    s.settimeout(idle)
    acc = b""
    out = []
    while True:
        try:
            c = s.recv(65536)
        except socket.timeout:
            break
        except OSError:
            break
        if not c:
            out.append((-1, b"<EOF>"))
            break
        acc += c
        while len(acc) >= 11:
            if acc[:2] != b"HW":
                return out
            hsz = struct.unpack(">H", acc[5:7])[0]
            dsz = struct.unpack(">I", acc[7:11])[0]
            if len(acc) < 11 + hsz + dsz:
                break
            out.append((parse_pb(acc[11:11 + hsz]).get(2, 0),
                        acc[11 + hsz:11 + hsz + dsz]))
            acc = acc[11 + hsz + dsz:]
        if len(acc) > maxsize:
            break
    return out


def _hs(sid, auth, buf):
    payload = (pb(1, BANNER, 2) + pb(2, auth) + pb(3, sid) +
               pb(4, b"", 2) + pb(5, buf, 2) + pb(6, VER, 2))
    return frame(0, CMD_HANDSHAKE, payload)


class Hdc(object):
    def __init__(self, port=PORT):
        self.port = port
        self.sock = None
        self.sid = int(time.time() * 1000) % 2000000 + 10000

    def connect(self, host="127.0.0.1"):
        self.sock = socket.socket()
        self.sock.settimeout(6)
        self.sock.connect((host, self.port))
        return self

    def auth(self, hostname="hdcpy"):
        """返回 (ok, 说明)。失败时说明里带 daemon 的错误码。"""
        if not (os.path.exists(KEY) and os.path.exists(PUB)):
            return False, "缺少密钥 %s（先跑 hdc keygen）" % KEY
        # 1) AUTH_NONE，带上特性协商，否则会被判 not support conn validation
        self.sock.sendall(_hs(self.sid, 0,
                              tlv("supportfeatures", VER.decode() + ",tcp,ohos") +
                              tlv("authtype", "1")))
        r = _read(self.sock, 2.0)
        if not any(c == 1 and parse_pb(d).get(2) == 3 for c, d in r):
            return False, "首轮握手异常: %r" % [(c, parse_pb(d).get(2)) for c, d in r]
        # 2) AUTH_PUBLICKEY，buf 必须是 hostname + 0x0c + PEM(625B)，不能夹 TLV
        with open(PUB, "rb") as f:
            pem = f.read()                    # 不 strip，尾换行属于 625 字节的一部分
        if len(pem) != 625:
            return False, "PEM 长度 %d，daemon 白名单按 625 字节匹配" % len(pem)
        self.sock.sendall(_hs(self.sid, 3, hostname.encode() + SEP + pem))
        token = None
        for c, d in _read(self.sock, 10.0):
            if c != 1:
                continue
            h = parse_pb(d)
            emg = h.get(4) or b""
            if h.get(2) == 2 and h.get(5):
                token = h.get(5)
            elif emg:
                return False, emg.decode("utf8", "ignore").split("\r\n")[0]
        if not token:
            return False, "未收到 token（可能需要先在设备上点允许）"
        # 3) AUTH_SIGNATURE：RSA-PSS + SHA512
        tmp = "/tmp/.hdc_tok_%d" % os.getpid()
        with open(tmp, "wb") as f:
            f.write(token)
        try:
            p = subprocess.run(["/system/bin/openssl", "dgst", "-sha512",
                                "-sigopt", "rsa_padding_mode:pss",
                                "-sigopt", "rsa_pss_saltlen:digest",
                                "-sign", KEY, tmp], capture_output=True)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        if p.returncode != 0 or not p.stdout:
            return False, "签名失败: %r" % p.stderr[:120]
        self.sock.sendall(_hs(self.sid, 2, base64.b64encode(p.stdout)))
        for c, d in _read(self.sock, 8.0):
            if c != 1:
                continue
            h = parse_pb(d)
            if h.get(2) == 4 and not (h.get(4) or b""):
                return True, "AUTH_OK"
            if h.get(4):
                return False, h.get(4).decode("utf8", "ignore").split("\r\n")[0]
        return False, "认证无最终响应"

    def shell(self, cmd, timeout=20.0):
        self.sock.sendall(frame(0, CMD_UNITY_EXECUTE, (cmd + "\n").encode()))
        out = b""
        for c, d in _read(self.sock, timeout):
            if c == CMD_OUT:
                out += d
            elif c == 9:
                out += b"[ERR]" + d
        return out.decode("utf8", "ignore").replace("\x00", "").rstrip("\n")

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


def parse_argv(argv):
    port, multi, cmds = PORT, False, []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--port":
            port = int(argv[i + 1]); i += 2
        elif a == "-m":
            multi = True; i += 1
        else:
            cmds.append(a); i += 1
    return port, multi, cmds


def main():
    port, multi, cmds = parse_argv(sys.argv[1:])
    if not cmds:
        print(__doc__)
        return 2
    h = Hdc(port).connect()
    try:
        ok, msg = h.auth()
        if not ok:
            sys.stderr.write("[auth failed] %s\n" % msg)
            return 1
        if multi:
            for c in cmds:
                print("$ %s" % c)
                print(h.shell(c))
                print()
        else:
            print(h.shell(cmds[0]))
        return 0
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
