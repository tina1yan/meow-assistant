"""Follow ClientLocalLog PVE and SKILL_WIN_DIAG files. No game process access."""
from __future__ import annotations

import os
import time
from pathlib import Path

from yylogs.clv2_log import Clv2Error, read_records

FRESH_SECONDS = 30
MAX_FILES = 12
WATCH = ("pve", "skill_win_diag")
_CACHE = {}


def candidate_roots(workspace=None):
    roots = []
    configured = os.environ.get("MEOW_CLIENT_LOG")
    if configured:
        roots.append(Path(configured))
    if workspace:
        roots.append(Path(workspace) / "logs_research" / "client_logs")
    roots.append(Path(r"D:\yysls\yysls_fast\LocalData\ClientLocalLog"))
    seen = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        if root.is_dir() and not root.is_symlink():
            yield root


def _wanted(path: Path):
    parts = {part.lower() for part in path.parts}
    return path.suffix.lower() == ".bin" and bool(parts & set(WATCH))


def _log_files(root: Path):
    found = []
    try:
        for path in root.rglob("*.bin"):
            if path.is_symlink() or not path.is_file() or not _wanted(path):
                continue
            found.append(path)
            if len(found) >= 400:
                break
    except OSError:
        return []
    found.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return found[:MAX_FILES]


def inspect(workspace=None, *, now=None):
    now = time.time() if now is None else now
    roots = list(candidate_roots(workspace))
    if not roots:
        return {
            "found": False,
            "fresh": False,
            "records": 0,
            "text": "未找到 ClientLocalLog。可设置 MEOW_CLIENT_LOG，或把 PVE 与 SKILL_WIN_DIAG 日志复制到资料目录 logs_research\\client_logs。",
        }
    newest = None
    records = 0
    errors = 0
    kinds = set()
    for root in roots:
        for path in _log_files(root):
            try:
                stat = path.stat()
                if newest is None or stat.st_mtime > newest:
                    newest = stat.st_mtime
                if stat.st_size <= 0 or stat.st_size > 64 * 1024 * 1024:
                    continue
                key = (str(path), stat.st_mtime_ns, stat.st_size)
                cached = _CACHE.get(key)
                if cached is None:
                    cached, _ = read_records(path.read_bytes(), limit=4000)
                    if len(_CACHE) > 24:
                        _CACHE.clear()
                    _CACHE[key] = cached
                records += len(cached)
                for part in path.parts:
                    if part.lower() in WATCH:
                        kinds.add(part)
            except (OSError, Clv2Error, ValueError):
                errors += 1
    fresh = bool(newest and 0 <= now - newest <= FRESH_SECONDS)
    if records:
        label = "、".join(sorted(kinds)) or "日志"
        text = f"原生日志已解开 {records} 条（{label}）。"
    else:
        text = "找到 ClientLocalLog，但 PVE 与 SKILL_WIN_DIAG 里还没有可读的 CLv2 记录。"
        if errors:
            text += " 部分文件无法按当前格式解开。"
    if fresh:
        text = "原生日志正在更新 · " + text
    elif newest:
        text = "原生日志暂未更新 · " + text
    return {"found": True, "fresh": fresh, "records": records, "text": text}
