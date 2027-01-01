"""Live status when YYLOGS Packet is not producing a session."""
from __future__ import annotations

from yylogs.client_gate import explain, inspect_clients
from yylogs.liquidzk_source import client_supported
from yylogs.native_log_source import inspect as inspect_native
from yylogs.packet_drop import describe_drop
from yylogs.packet_gate import inspect_capture


def _liquidzk_note(report):
    clients = report.get("clients") or {}
    rh = clients.get("win64rh") or {}
    dx = clients.get("win64r") or {}
    if not report.get("lists"):
        return "未读到燕云 logs 的客户端名单。"
    if rh.get("found") and not rh.get("supported"):
        text = "当前 Win64rh 也不在燕云 logs 0.5.15 的适配名单里。"
        if dx.get("found") and dx.get("supported"):
            text += " 该名单包含本机 Win64r（DX11）。"
        return text
    if dx.get("found") and dx.get("supported"):
        return "本机 Win64r 在燕云 logs 名单中。"
    return "已读到燕云 logs 名单。"


def fallback_status(workspace, yylogs_text, *, now=None):
    native = inspect_native(workspace, now=now)
    clients = inspect_clients()
    liquid = client_supported()
    drop = describe_drop()
    packet = inspect_capture()
    parts = [explain(clients), _liquidzk_note(liquid)]
    dx = (clients.get("clients") or {}).get("win64r") or {}
    liquid_dx = (liquid.get("clients") or {}).get("win64r") or {}
    if (dx.get("supported") or liquid_dx.get("supported")) and "Win64r" not in parts[0]:
        parts.append("本机 Win64r（DX11）仍有采集端列入适配，可先改用该客户端以恢复实时机制数据。")
    parts.append("原生日志只作离线补充，不能提供转镜所需的实时朝向。")
    parts.append(native["text"])
    if drop["present"]:
        parts.append(drop["text"])
    if yylogs_text:
        parts.append(yylogs_text)
    if packet["blocked"]:
        parts.append("不解密游戏流量")
    return {
        "connected": False,
        "text": "  ·  ".join(part for part in parts if part),
        "native": native,
        "clients": clients,
        "liquidzk": liquid,
    }
