"""Packet source gate. Capture may be possible; parsing live combat is not.

Public collector notes describe the game stream as per-session RC4 over KCP.
Those notes also say a new client build is adapted by reading cipher state from
the running client. Meow does not read process memory, inject, or decrypt that
stream. This module only reports whether a capture driver is present and why
payload parsing stays closed.
"""
from __future__ import annotations

import os
from pathlib import Path

BLOCKER = (
    "游戏战斗流量按公开资料为会话级 RC4 加密。"
    "解密需要读取游戏进程里的会话状态，本程序不读内存、不注入、不改客户端。"
    "本程序不解密流量，实时战斗改读游戏自己写出的 ClientLocalLog。"
)


def npcap_present():
    if os.name != "nt":
        return False
    root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    names = ("wpcap.dll", "Packet.dll")
    folders = (root / "System32" / "Npc", root / "System32")
    return any((folder / name).is_file() for folder in folders for name in names)


def inspect_capture():
    present = npcap_present()
    return {
        "driver": present,
        "blocked": True,
        "parse": False,
        "text": BLOCKER if not present else "已看到抓包驱动，但" + BLOCKER,
    }
