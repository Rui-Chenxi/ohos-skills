#!/usr/bin/env python3
"""hdc 无线调试客户端：认证 + 远程 shell（纯 Python，无外部依赖）

已在 HarmonyOS 7 (hdc daemon Ver: 3.2.0f) 实测通过。

用法:
  python3 hdc_shell.py "id"                       # 执行单条命令
  python3 hdc_shell.py -m "ls /storage" "df"      # 同一会话连续执行多条
  python3 hdc_shell.py --stream "top -n 1"        # 边收边打印（长任务）
  python3 hdc_shell.py --rc "test -f /x"          # 透传远端退出码给本进程
  python3 hdc_shell.py --host 192.168.1.20 "id"   # 连局域网里的对端设备
  python3 hdc_shell.py --port 39887 "mount"       # 指定端口

认证流程（daemon 侧源码 developtools_hdc/master）:
  1) authType=AUTH_NONE(0)  → daemon 回 AUTH_PUBLICKEY(3)，且会话里生成 token
  2) authType=AUTH_PUBLICKEY(3) + buf = hostname + "\\x0c" + PEM
     → daemon 查 /data/service/el1/public/hdc/hdc_keys；不在则弹窗
     → 回 AUTH_SIGNATURE(2) + buf = token
  3) authType=AUTH_SIGNATURE(2) + buf = base64(sig)
     sig = RSA-PSS(SHA512) over token，saltlen=digest
     → 回 AUTH_OK(4)

关键坑:
  * 版本串必须带 "Ver: " 前缀且等于 daemon 版本（否则 E000001 版本太低）
    R1 起可 --ver 覆盖；默认 3.2.0f。查真值: param get const.hdc.version
  * buf 里 hostname 与 pubkey 用 \\x0c 分隔，PEM 尾换行不可 strip（丢 1 字节 →
    AlreadyInKnownHosts 长度校验失败 → 每次都重新弹窗）
  * 签名必须 PSS+SHA512；用 PKCS1v15 或 SHA256 一律 E000010
  * sessionId 每次连接取不同值，重复 sid 会被 daemon 直接断开

R1 变更（2026-12-12）:
  * 帧驱动结束：每条命令收尾有 cmd=2 结束帧，收到即返回。原先靠 socket 空闲
    超时判定，单条命令要空等满 20 秒，现降到亚秒级。
  * 新增 --host / --ver / --name / --idle / --stream / --rc。
  * PEM 长度不再是硬失败（换密钥位数或 hostname 时仅告警）。
"""
import base64
import os
import re
import socket
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hdc import CMD_HANDSHAKE, CMD_UNITY_EXECUTE, frame, parse_pb, pb  # noqa: E402

HOME = os.path.expanduser("~")
KEY = os.path.join(HOME, ".harmony", "hdckey")
PUB = KEY + ".pub"
VER = b"Ver: 3.2.0f"          # 必须与 daemon 一致；--ver 可覆盖
PORT = 39887                   # 查: param get persist.hdc.port
SEP = b"\x0c"
CMD_END = 2                    # 命令结束帧
CMD_ERR = 9
CMD_OUT = 10
OPENSSL = "/system/bin/openssl"


def _q(p):
    """shell 单引号转义。"""
    return "'" + str(p).replace("'", "'\\''") + "'"


def _h(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.0f%s" % (n, unit) if unit == "B" else "%.1f%s" % (n, unit)
        n /= 1024.0


def tlv(tag, val):
    if isinstance(val, bytes):
        val = val.decode()
    return (tag.ljust(16, " ") + str(len(val)).ljust(16, " ") + val).encode()


def recv_frames(s, idle=5.0, until=None, on_frame=None, maxsize=64 << 20, carry=None):
    """收帧直到 until(channel, cmd, body) 为真 / EOF / 空闲超时。

    返回 (frames, why)，why ∈ {"done", "eof", "idle", "overflow"}。
    frames 元素为 (channel, cmd, body)。

    carry 传 [b""]，会把"一次 recv 里没解析完的半帧"存回去，
    供下一次调用继续——否则跨命令/跨阶段的分片会错位一格。
    """
    s.settimeout(idle)
    acc = carry[0] if carry is not None else b""
    frames = []
    while True:
        try:
            chunk = s.recv(65536)
        except socket.timeout:
            if carry is not None:
                carry[0] = acc
            return frames, "idle"
        except OSError:
            if carry is not None:
                carry[0] = acc
            return frames, "eof"
        if not chunk:
            if carry is not None:
                carry[0] = acc
            return frames, "eof"
        acc += chunk
        while len(acc) >= 11:
            if acc[:2] != b"HW":                 # 失步：跳到下一个帧头
                i = acc.find(b"HW", 1)
                if i < 0:
                    acc = b""
                    break
                acc = acc[i:]
                continue
            hsz = struct.unpack(">H", acc[5:7])[0]
            dsz = struct.unpack(">I", acc[7:11])[0]
            if len(acc) < 11 + hsz + dsz:
                break                            # 半帧，继续收
            head = parse_pb(acc[11:11 + hsz])
            body = acc[11 + hsz:11 + hsz + dsz]
            acc = acc[11 + hsz + dsz:]
            item = (head.get(1) or 0, head.get(2) or 0, body)
            frames.append(item)
            if on_frame:
                on_frame(*item)
            if until and until(*item):
                if carry is not None:
                    carry[0] = acc
                return frames, "done"
        if len(acc) > maxsize:
            if carry is not None:
                carry[0] = b""
            return frames, "overflow"


def _hs(sid, auth, buf, ver=VER):
    payload = (pb(1, b"OHOS HDC", 2) + pb(2, auth) + pb(3, sid) +
               pb(4, b"", 2) + pb(5, buf, 2) + pb(6, ver, 2))
    return frame(0, CMD_HANDSHAKE, payload)


def _hs_reply(ch, cmd, body):
    """握手响应：cmd==1 且带 authType(2) 字段。"""
    return ch == 0 and cmd == CMD_HANDSHAKE and parse_pb(body).get(2) is not None


class Hdc(object):
    def __init__(self, port=PORT, host="127.0.0.1", ver=VER, name=b"hdcpy", key=KEY):
        self.port = port
        self.host = host
        self.ver = ver.encode() if isinstance(ver, str) else ver
        self.name = name.encode() if isinstance(name, str) else name
        self.key = key
        self.sock = None
        self._carry = [b""]
        self.sid = int(time.time() * 1000) % 2000000 + 10000

    def connect(self, host=None):
        self.sock = socket.socket()
        self.sock.settimeout(6)
        self.sock.connect((host or self.host, self.port))
        return self

    def auth(self):
        """返回 (ok, 说明)。失败时说明里带 daemon 的错误码。"""
        pub = self.key + ".pub"
        if not (os.path.exists(self.key) and os.path.exists(pub)):
            return False, "缺少密钥 %s（先跑 hdc keygen）" % self.key
        # 1) AUTH_NONE，带特性协商，否则被判 not support conn validation
        self.sock.sendall(_hs(self.sid, 0,
                              tlv("supportfeatures", self.ver.decode() + ",tcp,ohos") +
                              tlv("authtype", "1"), self.ver))
        frames, _ = recv_frames(self.sock, 3.0, until=_hs_reply, carry=self._carry)
        if not any(parse_pb(b).get(2) == 3 for ch, c, b in frames if c == CMD_HANDSHAKE):
            return False, "首轮握手异常: %r" % [(c, parse_pb(b).get(2)) for _, c, b in frames]
        # 2) AUTH_PUBLICKEY，buf = hostname + 0x0c + PEM（不 strip）
        with open(pub, "rb") as f:
            pem = f.read()                   # 尾换行属于 PEM 的一部分
        if len(pem) != 625:
            sys.stderr.write("[warn] PEM %d 字节（RSA-3072 通常 625）。继续尝试，"
                             "失败多为密钥位数或 --name 与白名单不符。\n" % len(pem))
        self.sock.sendall(_hs(self.sid, 3, self.name + SEP + pem, self.ver))

        def _auth_final(ch, c, b):
            if c != CMD_HANDSHAKE:
                return False
            h = parse_pb(b)
            t = h.get(2) or 0
            return t in (2, 5) or bool(h.get(4))
        frames, _ = recv_frames(self.sock, 12.0, until=_auth_final, carry=self._carry)
        token = None
        for ch, c, b in frames:
            if c != CMD_HANDSHAKE:
                continue
            h = parse_pb(b)
            emg = h.get(4) or b""
            if h.get(2) == 2 and h.get(5):
                token = h.get(5)
            elif emg:
                return False, emg.decode("utf8", "ignore").split("\r\n")[0]
        if not token:
            return False, "未收到 token（可能需先在设备上点允许）"
        # 3) AUTH_SIGNATURE：RSA-PSS + SHA512 + saltlen=digest
        tmp = "/tmp/.hdc_tok_%d" % os.getpid()
        with open(tmp, "wb") as f:
            f.write(token)
        try:
            p = subprocess.run([OPENSSL, "dgst", "-sha512",
                                "-sigopt", "rsa_padding_mode:pss",
                                "-sigopt", "rsa_pss_saltlen:digest",
                                "-sign", self.key, tmp], capture_output=True)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        if p.returncode != 0 or not p.stdout:
            return False, "签名失败: %r" % p.stderr[:120]
        self.sock.sendall(_hs(self.sid, 2, base64.b64encode(p.stdout), self.ver))

        def _ok(ch, c, b):
            if c != CMD_HANDSHAKE:
                return False
            h = parse_pb(b)
            return (h.get(2) or 0) in (4, 5) or bool(h.get(4))
        frames, _ = recv_frames(self.sock, 8.0, until=_ok, carry=self._carry)
        for ch, c, b in frames:
            if c != CMD_HANDSHAKE:
                continue
            h = parse_pb(b)
            if h.get(2) == 4 and not (h.get(4) or b""):
                self._carry[0] = b""
                self.drain(0.05)         # 排掉 daemon 的收尾残留，否则首条命令错位
                return True, "AUTH_OK"
            if h.get(4):
                return False, h.get(4).decode("utf8", "ignore").split("\r\n")[0]
        return False, "认证无最终响应"

    def drain(self, wait=0.0):
        """读掉 socket 里已到达的残留帧，不阻塞。认证结束后必须做一次。"""
        import select
        while True:
            try:
                r, _, _ = select.select([self.sock], [], [], wait)
            except (OSError, ValueError):
                return
            if not r:
                return
            try:
                if not self.sock.recv(65536):
                    return
            except (socket.timeout, OSError):
                return

    def begin(self, cmd):
        """只发命令、不等待。配对 wait()，用于需要先让对端连过来的场景。"""
        self.drain(0.02)
        payload = cmd if cmd.endswith("\n") else cmd + "\n"
        self.sock.sendall(frame(0, CMD_UNITY_EXECUTE, payload.encode()))

    def wait(self, timeout=120.0):
        """等上一条 begin() 的命令收尾，返回 stdout+stderr 文本。"""
        buf = []

        def emit(ch, c, body):
            if c in (CMD_OUT, CMD_ERR):
                buf.append(body)

        recv_frames(self.sock, timeout, until=lambda ch, c, b: c == CMD_END,
                    on_frame=emit, carry=self._carry)
        return b"".join(buf).decode("utf8", "ignore").replace("\x00", "").rstrip("\n")

    @staticmethod
    def _listen():
        ls = socket.socket()
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind(("127.0.0.1", 0))
        ls.listen(1)
        ls.settimeout(15)
        return ls, ls.getsockname()[1]

    def has_netcat(self):
        out = self.shell("command -v netcat || command -v nc", 5.0)
        return out.strip().split("\n")[0].strip()

    def push_file(self, src, dst, progress=True, chunk=1 << 20):
        """本机 → 设备。走 shell 域 netcat 回环，二进制安全、无 base64 膨胀。

        返回 (ok, 远端字节数)。失败抛 RuntimeError 或返回 (False, n)。
        """
        size = os.path.getsize(src)
        ls, port = self._listen()
        nc = self.has_netcat() or "netcat"
        self.begin("%s 127.0.0.1 %d > %s" % (nc, port, _q(dst)))
        try:
            conn, _ = ls.accept()
        except socket.timeout:
            ls.close()
            raise RuntimeError("shell 域未连回（netcat 不可用或被 SELinux 拦）")
        conn.settimeout(120)
        sent, t0 = 0, time.time()
        try:
            with open(src, "rb") as f:
                while True:
                    blk = f.read(chunk)
                    if not blk:
                        break
                    conn.sendall(blk)
                    sent += len(blk)
                    if progress and os.isatty(2):
                        el = max(time.time() - t0, 1e-6)
                        sys.stderr.write("\r%6.1f%%  %s / %s  %.0f MB/s" % (
                            sent * 100.0 / max(size, 1), _h(sent), _h(size), sent / el / 1048576))
                        sys.stderr.flush()
            conn.shutdown(socket.SHUT_WR)
        finally:
            conn.close()
            ls.close()
        if progress and os.isatty(2):
            sys.stderr.write("\n")
        self.wait(300.0)
        n = self._size(dst)
        return n == size, n

    def pull_file(self, src, dst, progress=True, chunk=1 << 16):
        """设备 → 本机。先问大小再按长度收，不依赖 netcat 关闭连接。"""
        try:
            size = int(self.shell("wc -c < %s" % _q(src), 15.0).strip().split()[0])
        except (ValueError, IndexError):
            return False, -1
        ls, port = self._listen()
        nc = self.has_netcat() or "netcat"
        self.begin("%s 127.0.0.1 %d < %s" % (nc, port, _q(src)))
        try:
            conn, _ = ls.accept()
        except socket.timeout:
            ls.close()
            raise RuntimeError("shell 域未连回（netcat 不可用或被 SELinux 拦）")
        conn.settimeout(120)
        got, t0 = 0, time.time()
        tmp = dst + ".part"
        try:
            with open(tmp, "wb") as f:
                while got < size:
                    blk = conn.recv(chunk)
                    if not blk:
                        break
                    f.write(blk)
                    got += len(blk)
                    if progress and os.isatty(2):
                        el = max(time.time() - t0, 1e-6)
                        sys.stderr.write("\r%6.1f%%  %s / %s  %.0f MB/s" % (
                            got * 100.0 / max(size, 1), _h(got), _h(size), got / el / 1048576))
                        sys.stderr.flush()
        finally:
            conn.close()
            ls.close()
            if progress and os.isatty(2):
                sys.stderr.write("\n")
        self.wait(120.0)
        if got == size:
            os.replace(tmp, dst)
        else:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return got == size, got

    def _size(self, path):
        try:
            return int(self.shell("wc -c < %s" % _q(path), 15.0).strip().split()[0])
        except (ValueError, IndexError):
            return -1

    def shell(self, cmd, timeout=5.0, stream=False, want_rc=False):
        """执行一条命令。收尾帧 cmd=2 到达即返回，不再空等。

        want_rc=True 时返回 (文本, 远端退出码)，否则只返回文本。
        """
        # 子 shell 包一层：exit 只退出子 shell，父 shell 还能回填退出码
        payload = ('(\n%s\n); echo "__HDC_RC=$?"\n' % cmd) if want_rc else cmd
        if not payload.endswith("\n"):
            payload += "\n"
        self.drain()
        self.sock.sendall(frame(0, CMD_UNITY_EXECUTE, payload.encode()))
        buf = []

        def emit(ch, c, body):
            if c in (CMD_OUT, CMD_ERR):
                buf.append(body)
                if stream:
                    sys.stdout.write(body.decode("utf8", "ignore"))
                    sys.stdout.flush()

        recv_frames(self.sock, timeout, until=lambda ch, c, b: c == CMD_END,
                    on_frame=emit, carry=self._carry)
        text = b"".join(buf).decode("utf8", "ignore").replace("\x00", "").rstrip("\n")
        rc = 0
        if want_rc:
            m = re.search(r"__HDC_RC=(\d+)\s*$", text)
            if m:
                rc = int(m.group(1))
                text = text[:m.start()].rstrip("\n")
        return (text, rc) if want_rc else text

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


def parse_argv(argv):
    opt = {"port": int(os.environ.get("HDC_PORT", PORT)), "host": "127.0.0.1",
           "ver": os.environ.get("HDC_VER", VER.decode()), "name": "hdcpy",
           "idle": 5.0, "multi": False, "stream": False, "rc": False,
           "quiet": False, "key": KEY}
    cmds, i = [], 0
    amap = {"--port": ("port", int), "--host": ("host", str), "--ver": ("ver", str),
            "--name": ("name", str), "--idle": ("idle", float), "--key": ("key", str)}
    while i < len(argv):
        a = argv[i]
        if a in amap:
            k, cast = amap[a]
            opt[k] = cast(argv[i + 1]); i += 2
        elif a == "-m":
            opt["multi"] = True; i += 1
        elif a == "--stream":
            opt["stream"] = True; i += 1
        elif a == "--rc":
            opt["rc"] = True; i += 1
        elif a in ("-q", "--quiet"):
            opt["quiet"] = True; i += 1
        elif a in ("-h", "--help"):
            print(__doc__); sys.exit(2)
        else:
            cmds.append(a); i += 1
    return opt, cmds


def main():
    opt, cmds = parse_argv(sys.argv[1:])
    if not cmds:
        print(__doc__)
        return 2
    h = Hdc(opt["port"], opt["host"], opt["ver"], opt["name"], opt["key"]).connect()
    rc = 0
    try:
        ok, msg = h.auth()
        if not ok:
            sys.stderr.write("[auth failed] %s\n" % msg)
            return 1
        h._carry[0] = b""
        h.drain(0.05)
        if opt["multi"]:
            for c in cmds:
                if not opt["quiet"]:
                    print("$ %s" % c)
                res = h.shell(c, opt["idle"], opt["stream"], opt["rc"])
                out, crc = res if opt["rc"] else (res, 0)
                print(out)
                print()
                if crc:
                    rc = crc
        else:
            res = h.shell(cmds[0], opt["idle"], opt["stream"], opt["rc"])
            out, crc = res if opt["rc"] else (res, 0)
            if not opt["stream"]:
                print(out)
            rc = crc
        return rc
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
