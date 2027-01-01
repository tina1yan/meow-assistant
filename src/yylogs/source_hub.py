"""Live status when YYLOGS Packet is not producing a session."""
from __future__ import annotations

from yylogs.client_gate import explain, inspect_clients
from yylogs.native_log_source import inspect as inspect_native
from yylogs.packet_drop import describe_drop
from yylogs.packet_gate import inspect_capture


def fallback_status(workspace, yylogs_text, *, now=None):
    native = inspect_native(workspace, now=now)
    clients = inspect_clients()
    drop = describe_drop()
    packet = inspect_capture()
    parts = [explain(clients), native["text"]]
    if drop["present"]:
        parts.append(drop["text"])
    if yylogs_text:
        parts.append(yylogs_text)
    if packet["blocked"]:
        parts.append("不解密游戏流量")
    return {
        "connected": bool(native["fresh"]),
        "text": "  ·  ".join(part for part in parts if part),
        "native": native,
        "clients": clients,
    }
