"""Small MessagePack reader for local log records. No third-party package."""
from __future__ import annotations

import struct


class MsgpackError(ValueError):
    pass


def unpack(data: bytes, *, max_items: int = 200000):
    value, offset = _read(data, 0, 0, max_items, [0])
    if offset != len(data):
        raise MsgpackError("trailing bytes")
    return value


def _read(data, pos, depth, max_items, seen):
    if depth > 32 or pos >= len(data):
        raise MsgpackError("truncated or too deep")
    seen[0] += 1
    if seen[0] > max_items:
        raise MsgpackError("too many items")
    tag = data[pos]
    pos += 1
    if tag <= 0x7F:
        return tag, pos
    if tag >= 0xE0:
        return tag - 0x100, pos
    if 0x80 <= tag <= 0x8F:
        return _map(data, pos, tag & 0x0F, depth, max_items, seen)
    if 0x90 <= tag <= 0x9F:
        return _array(data, pos, tag & 0x0F, depth, max_items, seen)
    if 0xA0 <= tag <= 0xBF:
        return _str(data, pos, tag & 0x1F)
    if tag == 0xC0:
        return None, pos
    if tag == 0xC2:
        return False, pos
    if tag == 0xC3:
        return True, pos
    if tag == 0xC4:
        return _bin(data, pos, 1)
    if tag == 0xC5:
        return _bin(data, pos, 2)
    if tag == 0xC6:
        return _bin(data, pos, 4)
    if tag == 0xCA:
        return _need(data, pos, 4, "!f")
    if tag == 0xCB:
        return _need(data, pos, 8, "!d")
    if tag == 0xCC:
        return _need(data, pos, 1, "!B")
    if tag == 0xCD:
        return _need(data, pos, 2, "!H")
    if tag == 0xCE:
        return _need(data, pos, 4, "!I")
    if tag == 0xCF:
        return _need(data, pos, 8, "!Q")
    if tag == 0xD0:
        return _need(data, pos, 1, "!b")
    if tag == 0xD1:
        return _need(data, pos, 2, "!h")
    if tag == 0xD2:
        return _need(data, pos, 4, "!i")
    if tag == 0xD3:
        return _need(data, pos, 8, "!q")
    if tag == 0xD9:
        size, pos = _need(data, pos, 1, "!B")
        return _str(data, pos, size)
    if tag == 0xDA:
        size, pos = _need(data, pos, 2, "!H")
        return _str(data, pos, size)
    if tag == 0xDB:
        size, pos = _need(data, pos, 4, "!I")
        return _str(data, pos, size)
    if tag == 0xDC:
        size, pos = _need(data, pos, 2, "!H")
        return _array(data, pos, size, depth, max_items, seen)
    if tag == 0xDD:
        size, pos = _need(data, pos, 4, "!I")
        return _array(data, pos, size, depth, max_items, seen)
    if tag == 0xDE:
        size, pos = _need(data, pos, 2, "!H")
        return _map(data, pos, size, depth, max_items, seen)
    if tag == 0xDF:
        size, pos = _need(data, pos, 4, "!I")
        return _map(data, pos, size, depth, max_items, seen)
    raise MsgpackError("unsupported tag")


def _need(data, pos, size, fmt):
    end = pos + size
    if end > len(data):
        raise MsgpackError("truncated")
    return struct.unpack(fmt, data[pos:end])[0], end


def _str(data, pos, size):
    end = pos + size
    if size > 1_000_000 or end > len(data):
        raise MsgpackError("bad string")
    return data[pos:end].decode("utf-8", "replace"), end


def _bin(data, pos, width):
    size, pos = _need(data, pos, width, {1: "!B", 2: "!H", 4: "!I"}[width])
    end = pos + size
    if size > 1_000_000 or end > len(data):
        raise MsgpackError("bad binary")
    return data[pos:end], end


def _array(data, pos, size, depth, max_items, seen):
    if size > 100000:
        raise MsgpackError("array too large")
    out = []
    for _ in range(size):
        item, pos = _read(data, pos, depth + 1, max_items, seen)
        out.append(item)
    return out, pos


def _map(data, pos, size, depth, max_items, seen):
    if size > 100000:
        raise MsgpackError("map too large")
    out = {}
    for _ in range(size):
        key, pos = _read(data, pos, depth + 1, max_items, seen)
        value, pos = _read(data, pos, depth + 1, max_items, seen)
        if isinstance(key, (str, int)):
            out[key] = value
    return out, pos
