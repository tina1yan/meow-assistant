"""Meow-owned engine and capture locations."""
from __future__ import annotations

import os
from pathlib import Path

from yylogs.runtime_paths import default_workspace, install_root

OLD_COMPONENT = "燕云竞速工具"
ENGINE_KEEP = (
    "runtime/packet",
    "runtime/python.exe",
    "runtime/python312.dll",
    "scripts",
    "yylogs",
    "COPYING",
    "NOTICE",
    "NOTICE.txt",
    "yylogs-install.json",
)
ENGINE_DROP = (
    "燕云竞速工具_py.exe",
    "战鉴版本适配器.exe",
    "code.pak",
)


def engine_root(install=None):
    return Path(install or install_root()) / "engine"


def capture_root(workspace=None):
    return Path(workspace or default_workspace()) / "captures"


def old_component_dirs(install=None):
    install = Path(install or install_root())
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    found = [
        install / "components" / OLD_COMPONENT,
        local / "Programs" / "MeowAssistant" / "components" / OLD_COMPONENT,
        local / "Programs" / "MeowAssistantReader" / "components" / OLD_COMPONENT,
    ]
    seen = set()
    for path in found:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if path.is_dir() and not path.is_symlink():
            yield path


def old_capture_dirs(workspace=None):
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    roaming = Path(os.environ.get("APPDATA") or (Path.home() / "AppData/Roaming"))
    workspace = Path(workspace or default_workspace())
    found = [
        workspace / "logs_research",
        local / "YYLOGS-Packet" / "logs_research",
        local / "YYLOGS" / "logs_research",
        local / "战鉴" / "logs_research",
        local / "ZhanJian" / "logs_research",
        local / "yysls",
        roaming / "yysls",
    ]
    for path in found:
        if path.is_dir() and not path.is_symlink():
            yield path
