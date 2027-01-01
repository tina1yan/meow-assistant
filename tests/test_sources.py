"""Offline checks for client allowlists, native logs, and the packet gate."""
from __future__ import annotations

import base64
import hashlib
import json
import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yylogs.client_gate import explain, inspect_clients
from yylogs.clv2_log import read_records
from yylogs.native_log_source import inspect
from yylogs.packet_gate import inspect_capture

XOR = b"netease_hex_xor_encrypt_key"


def _pack(value):
    if isinstance(value, int) and 0 <= value <= 0x7F:
        return bytes([value])
    if isinstance(value, int) and -32 <= value < 0:
        return bytes([value + 0x100])
    if isinstance(value, int) and 0 <= value <= 0xFFFF:
        return b"\xcd" + struct.pack("!H", value)
    if isinstance(value, list) and len(value) <= 15:
        return bytes([0x90 | len(value)]) + b"".join(_pack(item) for item in value)
    raise AssertionError(value)


def _clv2(records):
    out = bytearray(b"CLv2")
    for record in records:
        raw = zlib.compress(_pack(record))
        mixed = bytes(b ^ XOR[i % len(XOR)] for i, b in enumerate(raw))
        body = base64.b64encode(mixed)
        out += len(body).to_bytes(4, "big") + body
    return bytes(out)


def test_allowlist_message():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        packet = root / "packet"
        config = packet / "runtime" / "packet" / "config"
        config.mkdir(parents=True)
        game = root / "game"
        rh = game / "Win64rh"
        dx = game / "Win64r"
        rh.mkdir(parents=True)
        dx.mkdir(parents=True)
        (rh / "yysls.exe").write_bytes(b"rh-new")
        (dx / "yysls.exe").write_bytes(b"dx-old")
        rh_hash = hashlib.sha256(b"rh-new").hexdigest()
        dx_hash = hashlib.sha256(b"dx-old").hexdigest()
        (config / "win64rh-builds.json").write_text(json.dumps({"builds": []}), encoding="utf-8")
        (config / "client-build.json").write_text(json.dumps({
            "profiles": [{"id": "cn-win64r", "imageSha256": dx_hash}]
        }), encoding="utf-8")
        report = inspect_clients((packet,), (game,))
        assert report["clients"]["win64rh"]["sha256"] == rh_hash
        assert report["clients"]["win64rh"]["supported"] is False
        assert report["clients"]["win64r"]["supported"] is True
        text = explain(report)
        assert "版本尚未适配" in text and "Win64r" in text


def test_native_and_gate():
    gate = inspect_capture()
    assert gate["parse"] is False and gate["blocked"] is True
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "logs_research" / "client_logs" / "role" / "PVE"
        folder.mkdir(parents=True)
        blob = _clv2([[-2, 10, [7], [[3, 1, 0, 2, 450]]]])
        path = folder / "a.bin"
        path.write_bytes(blob)
        rows, _ = read_records(blob)
        assert rows[0][3][0][4] == 450
        report = inspect(Path(tmp), now=path.stat().st_mtime)
        assert report["found"] and report["records"] == 1 and report["fresh"]


if __name__ == "__main__":
    test_allowlist_message()
    test_native_and_gate()
    print("PASS source checks")
