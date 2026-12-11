#!/usr/bin/env python3
"""OpenHarmony HDC 帧/握手底层工具（纯 Python，无需 hdc 二进制）。

日常用 hdc_shell.py 就够了；本文件是协议层，供调试与复用。

协议来源：developtools_hdc src/common/{channel.h,session.h,serial_struct.h,define.h}

帧格式（PayloadHead，11 字节头，详见 references/protocol.md）：
  "HW" | reserve[2] | protoVer(0x01) | headSize:u16be | dataSize:u32be
  + headSize 字节 protobuf PayloadProtect{1:channelId, 2:commandFlag, 3:checkSum, 4:vCode=0x09}
  + dataSize 字节载荷

注意：本文件 connect() 里保留了「108 字节 ChannelHandShake」的老路径（照抄 hdc-js）。
HarmonyOS 7 真机**不接受**该握手，发了会被直接断连——真机只认上面的 PayloadHead 帧。
实际连真机请用 hdc_shell.Hdc，它跳过 108 字节阶段。

用法（对 mock 或已确认接受 ChannelHandShake 的 daemon）:
  python3 hdc.py list targets
  python3 hdc.py check server
  python3 hdc.py shell uname -a
  python3 hdc.py --host 127.0.0.1 --port 8710 --dump shell id
"""
import socket
import struct
import sys
import time

BANNER = b"OHOS HDC"
VCODE = 0x09
PROTO = 0x01
DEFAULT_VER = "3.2.0cTEST"

CMD_HANDSHAKE = 1
CMD_TARGET_LIST = 5
CMD_TARGET_ANY = 6
CMD_CHECK_SERVER = 11
CMD_UNITY_EXECUTE = 1001
CMD_UNITY_EXECUTE_EX = 1200
CMD_SHELL_INIT = 2000
CMD_SHELL_DATA = 2001

AUTH_NAMES = {0: "AUTH_NONE", 1: "AUTH_TOKEN", 2: "AUTH_SIGNATURE",
              3: "AUTH_PUBLICKEY", 4: "AUTH_OK", 5: "AUTH_FAIL",
              6: "AUTH_SSL_TLS_PSK"}


# ---------- protobuf wire ----------
def varint(n):
    out = bytearray()
    n &= 0xFFFFFFFF
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def pb(tag, val, wire=0):
    key = varint((tag << 3) | wire)
    if wire == 0:
        return key + varint(val)
    b = val.encode("utf-8") if isinstance(val, str) else bytes(val)
    return key + varint(len(b)) + b


def parse_pb(buf):
    out = {}
    i = 0
    n = len(buf)
    while i < n:
        tag = 0
        shift = 0
        while True:
            if i >= n:
                return out
            b = buf[i]; i += 1
            tag |= (b & 0x7F) << shift
            shift += 7
            if not (b & 0x80):
                break
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            v = 0; shift = 0
            while True:
                if i >= n:
                    return out
                b = buf[i]; i += 1
                v |= (b & 0x7F) << shift
                shift += 7
                if not (b & 0x80):
                    break
            out[field] = v
        elif wire == 2:
            ln = 0; shift = 0
            while True:
                if i >= n:
                    return out
                b = buf[i]; i += 1
                ln |= (b & 0x7F) << shift
                shift += 7
                if not (b & 0x80):
                    break
            out[field] = buf[i:i + ln]
            i += ln
        elif wire == 5:
            if i + 4 > n:
                return out
            out[field] = struct.unpack("<I", buf[i:i + 4])[0]; i += 4
        elif wire == 1:
            if i + 8 > n:
                return out
            out[field] = struct.unpack("<Q", buf[i:i + 8])[0]; i += 8
        else:
            return out
    return out


def frame(channel_id, cmd, data=b""):
    protect = (pb(1, channel_id) + pb(2, cmd) + pb(3, 0) + pb(4, VCODE))
    head = (b"HW" + b"\x00\x00" + bytes([PROTO]) +
            struct.pack(">H", len(protect)) + struct.pack(">I", len(data)))
    return head + protect + data


def hexdump(b, limit=64):
    return " ".join("%02x" % x for x in b[:limit]) + (" ..." if len(b) > limit else "")


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("对端关闭连接（已收 %d/%d 字节）" % (len(buf), n))
        buf += chunk
    return bytes(buf)


class HdcSession:
    def __init__(self, host="127.0.0.1", port=8710, timeout=10.0, dump=False):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.dump = dump
        self.sock = None
        self.channel_id = 0
        self.version = DEFAULT_VER
        self.auth = 0
        self._session_done = False   # 只有第一帧 cmd==1 是会话握手响应，之后同值视为数据

    def log(self, *a):
        sys.stderr.write(" ".join(str(x) for x in a) + "\n")
        sys.stderr.flush()

    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.settimeout(self.timeout)
        if self.dump:
            self.log("[tcp] connected %s:%d" % (self.host, self.port))

        hs = recv_exact(self.sock, 108)
        banner = hs[:12].rstrip(b"\x00")
        if not banner.startswith(BANNER):
            raise SystemExit("bad banner: %r" % banner)
        self.channel_id = struct.unpack(">I", hs[12:16])[0]
        self.version = hs[44:].rstrip(b"\x00").decode("latin1") or DEFAULT_VER
        if self.dump:
            self.log("[<-] server handshake ch=0x%08x ver=%r raw=%s"
                     % (self.channel_id, self.version, hexdump(hs)))

        reply = bytearray(108)
        reply[0:len(BANNER)] = BANNER
        struct.pack_into(">I", reply, 12, self.channel_id)
        vb = self.version.encode("latin1")[:63]
        reply[44:44 + len(vb)] = vb
        self.sock.sendall(bytes(reply))
        if self.dump:
            self.log("[->] client handshake raw=%s" % hexdump(reply))

        # session handshake
        ssh = (pb(1, BANNER, 2) + pb(2, 0) + pb(3, 1) +
               pb(4, b"", 2) + pb(5, b"", 2) + pb(6, self.version, 2))
        pkt = frame(self.channel_id, CMD_HANDSHAKE, ssh)
        self.sock.sendall(pkt)
        if self.dump:
            self.log("[->] session handshake raw=%s" % hexdump(pkt, 80))

    def send(self, cmd, data=b"", dump_note=""):
        pkt = frame(self.channel_id, cmd, data)
        self.sock.sendall(pkt)
        if self.dump:
            self.log("[->] cmd=%d len=%d %s raw=%s"
                     % (cmd, len(data), dump_note, hexdump(pkt, 48)))

    def pump(self, idle=1.5, stdout=None):
        """读帧直到空闲 idle 秒。返回 (总字节数, 是否收到 AUTH 响应)。"""
        stdout = stdout or sys.stdout.buffer
        self.sock.settimeout(idle)
        acc = bytearray()
        total = 0
        eof = False
        while True:
            try:
                chunk = self.sock.recv(65536)
                if not chunk:
                    eof = True
                    break
                acc += chunk
            except socket.timeout:
                break
            except OSError:
                eof = True
                break

            while len(acc) >= 11:
                if acc[:2] != b"HW":
                    if self.dump:
                        self.log("[!!] 非 HW 帧头，丢弃缓冲: %s" % hexdump(acc, 32))
                    acc = bytearray()
                    break
                head_size = struct.unpack(">H", acc[5:7])[0]
                data_size = struct.unpack(">I", acc[7:11])[0]
                total_len = 11 + head_size + data_size
                if len(acc) < total_len:
                    break
                pr = parse_pb(bytes(acc[11:11 + head_size]))
                data = bytes(acc[11 + head_size:total_len])
                del acc[:total_len]
                cmd = pr.get(2, 0)

                if cmd == CMD_HANDSHAKE and not self._session_done:
                    self._session_done = True
                    # SessionHandShake 载荷里 field2 = authType
                    ss = parse_pb(data)
                    at = ss.get(2, 0)
                    self.auth = at
                    if self.dump:
                        self.log("[<-] session reply authType=%d (%s) fields=%s"
                                 % (at, AUTH_NAMES.get(at, "?"),
                                    {k: (v if isinstance(v, int) else v[:32])
                                     for k, v in ss.items()}))
                else:
                    if self.dump:
                        self.log("[<-] cmd=%d len=%d raw=%s"
                                 % (cmd, data_size, hexdump(data, 32)))
                    if data:
                        stdout.write(data)
                        stdout.flush()
                        total += len(data)
        return total, eof


def main():
    args = sys.argv[1:]
    host, port, dump, idle = "127.0.0.1", 8710, False, 1.5
    words = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--host":
            host = args[i + 1]; i += 2
        elif a == "--port":
            port = int(args[i + 1]); i += 2
        elif a == "--dump":
            dump = True; i += 1
        elif a == "--idle":
            idle = float(args[i + 1]); i += 2
        else:
            words.append(a); i += 1

    cmdline = " ".join(words)
    s = HdcSession(host, port, dump=dump)
    try:
        s.connect()
    except Exception as e:
        sys.stderr.write("连接失败 %s:%d -> %s\n" % (host, port, e))
        return 3

    if cmdline.startswith("list targets") or cmdline == "list":
        s.send(CMD_TARGET_LIST, dump_note="list targets")
    elif cmdline.startswith("check server"):
        s.send(CMD_CHECK_SERVER, dump_note="check server")
    elif cmdline:
        # 单次执行：payload 是完整命令行，末尾换行
        s.send(CMD_UNITY_EXECUTE, (cmdline + "\n").encode(), dump_note=cmdline)
    else:
        sys.stderr.write("用法: hdc.py [--host H] [--port P] [--dump] <list targets|check server|shell ...>\n")
        return 2

    total, eof = s.pump(idle=idle)
    sys.stderr.write("\n[完成] 收到 %d 字节%s，authType=%s\n"
                     % (total, "（对端已断开）" if eof else "",
                        AUTH_NAMES.get(s.auth, s.auth)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
