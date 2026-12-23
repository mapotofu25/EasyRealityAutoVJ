# -*- coding: utf-8 -*-
"""最小 OSC 1.1 编解码，只覆盖 ERSND 用到的 i/f/s/b 与 bundle。

不引第三方库：发送端要能单文件打包，OSC 只是很薄的一层。
"""

import struct

_I = struct.Struct(">i")
_F = struct.Struct(">f")
_LEN = struct.Struct(">i")


def _pad(n):
    return (4 - (n % 4)) % 4


def _read_string(data, pos):
    end = data.find(b"\x00", pos)
    if end < 0:
        raise ValueError("unterminated string")
    raw = data[pos:end]
    pos = end + 1
    pos += _pad(pos)
    return raw.decode("utf-8", "replace"), pos


def _write_string(s):
    b = s.encode("utf-8")
    return b + b"\x00" * (1 + _pad(len(b) + 1))


def encode(address, args):
    """把一条 OSC 消息编码成 bytes。args 支持 int/float/str/bytes。"""
    out = bytearray(_write_string(address))
    tags = ","
    body = bytearray()
    for a in args:
        if isinstance(a, bool):
            a = int(a)
        if isinstance(a, int):
            tags += "i"
            body += _I.pack(a)
        elif isinstance(a, float):
            tags += "f"
            body += _F.pack(a)
        elif isinstance(a, bytes):
            tags += "b"
            body += _LEN.pack(len(a)) + a + b"\x00" * _pad(len(a))
        else:
            tags += "s"
            body += _write_string(str(a))
    out += _write_string(tags)
    out += body
    return bytes(out)


def _decode_message(data):
    address, pos = _read_string(data, 0)
    args = []
    if pos >= len(data):
        return address, args
    tags, pos = _read_string(data, pos)
    if not tags:
        return address, args
    if not tags.startswith(","):
        raise ValueError("bad type tag")
    for tag in tags[1:]:
        if tag == "i":
            args.append(_I.unpack_from(data, pos)[0])
            pos += 4
        elif tag == "f":
            args.append(_F.unpack_from(data, pos)[0])
            pos += 4
        elif tag == "s":
            s, pos = _read_string(data, pos)
            args.append(s)
        elif tag == "b":
            n = _LEN.unpack_from(data, pos)[0]
            pos += 4
            args.append(bytes(data[pos:pos + n]))
            pos += n + _pad(n)
        else:
            raise ValueError("unsupported tag %r" % (tag,))
    return address, args


def decode(data):
    """返回 [(address, [args...]), ...]；坏包返回 []，不抛异常。"""
    try:
        if not data:
            return []
        if data.startswith(b"#bundle\x00"):
            out = []
            pos = 16  # "#bundle\0" + 8 字节 timetag
            while pos + 4 <= len(data):
                n = _LEN.unpack_from(data, pos)[0]
                pos += 4
                if n <= 0 or pos + n > len(data):
                    break
                out.extend(decode(data[pos:pos + n]))
                pos += n
            return out
        return [_decode_message(data)]
    except Exception:                                            # noqa: BLE001
        return []
