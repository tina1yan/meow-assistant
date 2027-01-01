"""Read oh-my-yysls-logs local live output. No collector code is copied.

Public docs place captures under %APPDATA%\\oh-my-yysls-logs\\data\\captures.
The running client writes capture/latest.json and per-battle event journals.
This module only reads those files and the shipped client-build.json list.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from yylogs.client_gate import HEX, file_sha256, find_exe

FRESH_SECONDS = 8
MAX_JSON = 8 * 1024 * 1024


def _read_json(path: Path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_JSON:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def install_roots(extra=()):
    roots = []
    configured = os.environ.get("MEOW_LIQUIDZK_ROOT")
    if configured:
        roots.append(Path(configured))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Programs" / "oh-my-yysls-logs")
    roots.extend(Path(item) for item in extra)
    for root in roots:
        if root.is_dir() and not root.is_symlink():
            yield root


def capture_roots(extra=()):
    roots = []
    configured = os.environ.get("MEOW_LIQUIDZK_CAPTURES")
    if configured:
        roots.append(Path(configured))
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata)
        roots.extend((
            base / "oh-my-yysls-logs" / "data" / "captures",
            base / "LQ-yysls-Logs" / "data" / "captures",
            base / "LQ-yysls-Logs",
        ))
    roots.extend(Path(item) for item in extra)
    seen = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        if root.is_dir() and not root.is_symlink():
            yield root
            sources = _read_json(root / "capture-sources.json")
            if sources:
                for item in sources.get("roots") or sources.get("paths") or []:
                    path = Path(item) if isinstance(item, str) else None
                    if path and path.is_dir() and not path.is_symlink():
                        yield path


def supported_hashes(extra_install=()):
    found = set()
    files = []
    for root in install_roots(extra_install):
        path = root / "resources" / "collector" / "config" / "client-build.json"
        data = _read_json(path)
        if not data:
            continue
        files.append(str(path))
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, str) and HEX.fullmatch(item):
                found.add(item.lower())
    return found, files


def client_supported(extra_install=(), extra_game=()):
    hashes, files = supported_hashes(extra_install)
    report = {"lists": bool(files), "clients": {}}
    for variant in ("win64rh", "win64r"):
        path = find_exe(variant, extra_game)
        if path is None:
            report["clients"][variant] = {"found": False, "supported": False, "sha256": ""}
            continue
        digest = file_sha256(path)
        report["clients"][variant] = {
            "found": True,
            "supported": digest in hashes,
            "sha256": digest,
        }
    return report


def _latest_files(root: Path):
    found = []
    try:
        for path in root.rglob("latest.json"):
            if path.is_symlink() or not path.is_file() or path.parent.name != "capture":
                continue
            found.append(path)
            if len(found) >= 80:
                break
    except OSError:
        return []
    return found


def find_live(extra_captures=(), *, now=None):
    now = time.time() if now is None else now
    best = None
    for root in capture_roots(extra_captures):
        for latest in _latest_files(root):
            try:
                age = now - latest.stat().st_mtime
            except OSError:
                continue
            if age < -1 or age > FRESH_SECONDS:
                continue
            doc = _read_json(latest)
            if not doc:
                continue
            source = doc.get("source") or {}
            session = source.get("sessionId")
            if source.get("mode") not in (None, "live") or not isinstance(session, str) or not session:
                continue
            stamp = latest.stat().st_mtime
            if best is None or stamp > best["stamp"]:
                best = {
                    "capture": latest.parent,
                    "latest": latest,
                    "session": session,
                    "stamp": stamp,
                    "doc": doc,
                    "mirror": (latest.parent / "maoniang-mirror.json").is_file(),
                }
    return best
