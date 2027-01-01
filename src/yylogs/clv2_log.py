"""Read ClientLocalLog CLv2 files. Local files only; no game process access.

Public layout used here: magic CLv2, then records of a big-endian length and a
base64 body. Each body is base64, repeating-byte XOR, then zlib, then MessagePack.
The repeating key is the same public transport key documented for other local
HEX payloads. This module does not decrypt network traffic.
"""
from __future__ import annotations

import base64
import zlib

from yylogs.msgpack_lite import MsgpackError, unpack

MAGIC = b"CLv2"
# Public local-file transport key used by the client's HEX wrappers.
_XOR = b"netease_hex_xor_encrypt_key"
MAX_FILE = 64 * 1024 * 1024
MAX_RECORD = 8 * 1024 * 1024


class Clv2Error(ValueError):
    pass


def _xor(data: bytes) -> bytes:
    key = _XOR
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def decode_body(body: bytes):
    raw = zlib.decompress(_xor(base64.b64decode(body, validate=False)))
    if len(raw) > MAX_RECORD:
        raise Clv2Error("record too large")
    return unpack(raw)


def iter_records(data: bytes, *, start: int = 4):
    """Yield (next_offset, record). Stops before a truncated tail."""
    if not data.startswith(MAGIC):
        raise Clv2Error("not a CLv2 log")
    pos = start
    while pos + 4 <= len(data):
        size = int.from_bytes(data[pos:pos + 4], "big")
        if size <= 0 or size > MAX_RECORD:
            raise Clv2Error("bad record length")
        end = pos + 4 + size
        if end > len(data):
            return
        try:
            record = decode_body(data[pos + 4:end])
        except (ValueError, zlib.error, MsgpackError) as exc:
            raise Clv2Error("record decode failed") from exc
        pos = end
        yield pos, record


def read_records(data: bytes, *, limit: int = 20000):
    if len(data) > MAX_FILE:
        raise Clv2Error("log too large")
    rows = []
    offset = 4
    for offset, record in iter_records(data):
        rows.append(record)
        if len(rows) >= limit:
            break
    return rows, offset
