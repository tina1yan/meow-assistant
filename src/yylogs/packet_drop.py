"""Read a dropped Packet profile folder without reinstalling or launching it.

Place an updated upstream tree, or only its config JSON files, under
%LOCALAPPDATA%\\MeowAssistant\\components\\packet-drop. Meow reads the allowlists
from that folder. It does not execute dropped programs or replace the original
YYLOGS installation.
"""
from __future__ import annotations

from pathlib import Path

from yylogs.runtime_paths import default_workspace

DROP_NAME = "packet-drop"


def drop_dir():
    return default_workspace() / "components" / DROP_NAME


def describe_drop():
    path = drop_dir()
    if path is None or not path.is_dir() or path.is_symlink():
        return {"present": False, "text": "未放入单独的 Packet 配置目录。"}
    configs = []
    for folder in (path / "runtime" / "packet" / "config", path / "config", path):
        if not folder.is_dir():
            continue
        for name in ("win64rh-builds.json", "client-build.json"):
            item = folder / name
            if item.is_file() and not item.is_symlink():
                configs.append(name)
    if not configs:
        return {"present": True, "text": "packet-drop 目录在，但没有找到客户端名单 JSON。"}
    return {
        "present": True,
        "text": "已读取单独放入的 Packet 名单：" + "、".join(sorted(set(configs))) + "。原安装目录未改动。",
    }
