"""Compare the installed game executable with Packet's published allowlists.

Packet admits a client by the SHA-256 of yysls.exe. This module only reads
those local JSON lists and hashes the executable. It does not open the game
process, derive a decoding profile, or decrypt traffic.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

HEX = re.compile(r"^[a-fA-F0-9]{64}$")
LIST_NAMES = ("win64rh-builds.json", "client-build.json")
MAX_JSON = 8 * 1024 * 1024
_HASH_CACHE = {}


def _read_json(path: Path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_JSON:
            return None
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _collect_hashes(value, found):
    if isinstance(value, str) and HEX.fullmatch(value):
        found.add(value.lower())
    elif isinstance(value, dict):
        for item in value.values():
            _collect_hashes(item, found)
    elif isinstance(value, list):
        for item in value:
            _collect_hashes(item, found)


def packet_roots(extra=()):
    roots = []
    try:
        from yylogs.yylogs_release import _directories
        roots.extend(path for path, _label in _directories())
    except (ImportError, OSError, RuntimeError):
        pass
    try:
        from yylogs.runtime_paths import install_root
        roots.append(install_root() / "engine")
    except (ImportError, OSError):
        pass
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local)
        roots.append(base / "MeowAssistant" / "components" / "packet-drop")
        store = base / "MeowAssistant" / "components" / "YYLOGS-Packet"
        if store.is_dir() and not store.is_symlink():
            try:
                roots.extend(path.parent for path in store.rglob("runtime") if path.is_dir())
            except OSError:
                pass
    roots.extend(Path(item) for item in extra)
    seen = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        if root.is_dir() and not root.is_symlink():
            yield root


def allowlists(extra_roots=()):
    """Return {variant: set(sha256)} from Packet config files that exist."""
    lists = {"win64rh": set(), "win64r": set(), "any": set()}
    files = []
    for root in packet_roots(extra_roots):
        for folder in (root / "runtime" / "packet" / "config", root / "packet" / "config", root / "config", root):
            for name in LIST_NAMES:
                path = folder / name
                data = _read_json(path)
                if data is None:
                    continue
                found = set()
                _collect_hashes(data, found)
                files.append(str(path))
                lists["any"].update(found)
                if name.startswith("win64rh"):
                    lists["win64rh"].update(found)
                else:
                    # client-build.json holds both variants; keep the union
                    # and also split by nearby labels when present.
                    lists["any"].update(found)
                    _split_labeled(data, lists)
    return lists, files


def _split_labeled(value, lists, hint=""):
    if isinstance(value, dict):
        label = " ".join(str(value.get(key, "")) for key in ("id", "build", "gamePath", "variant", "client"))
        text = (hint + " " + label).lower()
        next_hint = "win64rh" if "win64rh" in text else "win64r" if "win64r" in text else hint
        for item in value.values():
            _split_labeled(item, lists, next_hint)
    elif isinstance(value, list):
        for item in value:
            _split_labeled(item, lists, hint)
    elif isinstance(value, str) and HEX.fullmatch(value) and hint in ("win64rh", "win64r"):
        lists[hint].add(value.lower())


def game_roots(extra=()):
    roots = []
    configured = os.environ.get("MEOW_GAME_ROOT")
    if configured:
        roots.append(Path(configured))
    log = os.environ.get("MEOW_CLIENT_LOG")
    if log:
        path = Path(log)
        for parent in (path, *path.parents):
            if parent.name.lower() == "localdata":
                roots.append(parent.parent)
                break
    roots.append(Path(r"D:\yysls\yysls_fast"))
    roots.extend(Path(item) for item in extra)
    seen = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        if root.is_dir() and not root.is_symlink():
            yield root


def find_exe(variant, extra_roots=()):
    name = "Win64rh" if variant == "win64rh" else "Win64r"
    for root in game_roots(extra_roots):
        for path in (root / name / "yysls.exe", root / name.lower() / "yysls.exe"):
            if path.is_file() and not path.is_symlink():
                return path
    return None


def file_sha256(path: Path):
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _HASH_CACHE.get(key)
    if cached:
        return cached
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    value = digest.hexdigest()
    if len(_HASH_CACHE) > 8:
        _HASH_CACHE.clear()
    _HASH_CACHE[key] = value
    return value


def inspect_clients(extra_packet=(), extra_game=()):
    lists, files = allowlists(extra_packet)
    report = {"lists": bool(files), "files": files, "clients": {}}
    for variant in ("win64rh", "win64r"):
        path = find_exe(variant, extra_game)
        if path is None:
            report["clients"][variant] = {"found": False, "supported": False, "sha256": ""}
            continue
        digest = file_sha256(path)
        known = lists[variant] or lists["any"]
        report["clients"][variant] = {
            "found": True,
            "supported": digest in known,
            "sha256": digest,
            "size": path.stat().st_size,
        }
    return report


def explain(report):
    rh = report["clients"].get("win64rh") or {}
    dx = report["clients"].get("win64r") or {}
    if not report["lists"]:
        return "未读到 Packet 的客户端名单，无法判断当前游戏程序是否已列入适配。"
    if rh.get("found") and not rh.get("supported"):
        text = (
            "当前 Win64rh 的 yysls.exe 不在 Packet 的适配名单里，"
            "所以采集端提示「版本尚未适配」。"
            "这是名单缺少这份程序哈希，不是喵喵界面自己拒绝。"
        )
        if dx.get("found") and dx.get("supported"):
            text += " 本机 Win64r（DX11）的 yysls.exe 仍在名单中，可先改用该客户端以恢复实时采集。"
        elif dx.get("found"):
            text += " 本机 Win64r 的程序也不在当前名单中。"
        else:
            text += " 若本机另有仍受支持的 Win64r 客户端，可先改用 DX11。"
        return text
    if rh.get("found") and rh.get("supported"):
        return "当前 Win64rh 程序已在 Packet 名单中。若仍无实时数据，请看原生日志或已导入战报。"
    if dx.get("found") and dx.get("supported"):
        return "未找到 Win64rh 程序。本机 Win64r 程序在 Packet 名单中。"
    return "已读到 Packet 名单，但没有找到可核对的 yysls.exe。"
