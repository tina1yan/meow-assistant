"""Offline checks for client allowlists, native logs, and the packet gate."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yylogs.client_gate import explain, inspect_clients
from yylogs.clv2_log import read_records
from yylogs.collector_hub import choose_live, materialize_live
from yylogs.live_events import read_live_events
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
        older = Path(tmp) / "logs_research" / "client_logs" / "role" / "PVE"
        for index in range(401):
            stale = older / f"old-{index:03d}.bin"
            stale.write_bytes(b"CLv2")
            os.utime(stale, (1, 1))
        path.write_bytes(blob)
        newest = inspect(Path(tmp), now=path.stat().st_mtime)
        assert newest["fresh"] and newest["records"] == 1


def _stamp(now):
    return time_iso(now)


def time_iso(now):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(now, timezone.utc).isoformat()


def test_failover_prefers_supported_live_collector():
    now = 1_800_000_000
    choice = choose_live(
        [
            {"name": "yylogs", "live": False, "supports": False, "mirror": False, "stamp": 0},
            {"name": "liquidzk", "live": True, "supports": True, "mirror": False, "stamp": now},
        ]
    )
    assert choice["name"] == "liquidzk"


def test_failover_keeps_mirror_capable_collector():
    now = 1_800_000_000
    choice = choose_live(
        [
            {"name": "yylogs", "live": True, "supports": True, "mirror": True, "stamp": now - 1},
            {"name": "liquidzk", "live": True, "supports": True, "mirror": False, "stamp": now},
        ]
    )
    assert choice["name"] == "yylogs"


def test_common_feed_exposes_mechanic_events():
    now = 1_800_000_000.0
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "lq" / "sessions" / "s1" / "capture"
        battle = source / "battles" / "b1" / "events"
        battle.mkdir(parents=True)
        session = "sess-1"
        latest = {
            "source": {"mode": "live", "sessionId": session},
            "health": {"session": "valid", "status": "healthy", "gap": False, "stale": False},
            "lastPacketObservedAt": time_iso(now),
            "observedAt": time_iso(now),
            "battleTimer": {"phase": "active", "startObservedAt": time_iso(now - 10)},
            "encounterScene": {"present": True, "spaceHash": "room"},
            "actors": [],
        }
        (source / "latest.json").write_text(json.dumps(latest), encoding="utf-8")
        (battle / "action-events.jsonl").write_text(json.dumps({
            "observedAt": time_iso(now),
            "actionKind": "cast",
            "rawSkillId": "22800014",
            "source": {"sessionId": session},
        }) + "\n", encoding="utf-8")
        feed = materialize_live(root / "workspace", source, session)
        rows = read_live_events(feed, "action")
        assert rows and rows[0]["rawSkillId"] == "22800014"
        assert (feed / "latest.json").is_file()
        assert "manual_captures" in str(feed)
        session_root = feed.parents[3]
        service = json.loads((session_root / "packet" / "service.json").read_text(encoding="utf-8"))
        assert service["message"] == "采集已就绪"
        assert Path(service["latestPath"]).name == "latest.json"


if __name__ == "__main__":
    test_allowlist_message()
    test_native_and_gate()
    test_failover_prefers_supported_live_collector()
    test_failover_keeps_mirror_capable_collector()
    test_common_feed_exposes_mechanic_events()
    print("PASS source checks")
