"""One-time copy of the local packet engine and old capture output.

The public repository never stores engine configs, presets, evidence, or
runtime binaries. Migration copies them from this machine and leaves the
old folder in place.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from capture.paths import (
    ENGINE_DROP,
    ENGINE_KEEP,
    capture_root,
    engine_root,
    old_capture_dirs,
    old_component_dirs,
)

MARKER = "layout-migration.json"


def _copy_file(src: Path, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size == src.stat().st_size and dest.stat().st_mtime_ns >= src.stat().st_mtime_ns:
        return False
    shutil.copy2(src, dest)
    return True


def _copy_tree(src: Path, dest: Path):
    copied = 0
    if src.is_file() and not src.is_symlink():
        return int(_copy_file(src, dest))
    if not src.is_dir() or src.is_symlink():
        return 0
    for item in src.rglob("*"):
        if item.is_symlink() or not item.is_file():
            continue
        if _copy_file(item, dest / item.relative_to(src)):
            copied += 1
    return copied


def _backup(paths, backup_root: Path):
    backup_root.mkdir(parents=True, exist_ok=True)
    for path in paths:
        if not path.exists():
            continue
        target = backup_root / path.name
        if path.is_dir():
            if not target.exists():
                shutil.copytree(path, target, symlinks=False, ignore_dangling_symlinks=True)
        elif path.is_file() and not target.exists():
            shutil.copy2(path, target)


def migrate_layout(install, workspace, *, backup_root=None):
    install = Path(install)
    workspace = Path(workspace)
    engine = engine_root(install)
    captures = capture_root(workspace)
    marker = workspace / MARKER
    report = {
        "engine": str(engine),
        "captures": str(captures),
        "copied_engine_files": 0,
        "copied_capture_files": 0,
        "sources": [],
        "deleted": False,
        "already": marker.is_file(),
    }
    sources = list(old_component_dirs(install))
    outputs = list(old_capture_dirs(workspace))
    if backup_root is not None:
        _backup([*sources, *outputs, workspace], Path(backup_root))
    engine.mkdir(parents=True, exist_ok=True)
    for source in sources:
        report["sources"].append(str(source))
        packet = source / "runtime" / "packet"
        if packet.is_dir():
            report["copied_engine_files"] += _copy_tree(packet, engine / "packet")
        for rel in ENGINE_KEEP:
            if rel == "runtime/packet":
                continue
            item = source / rel
            if item.exists():
                report["copied_engine_files"] += _copy_tree(item, engine / rel)
        runtime = source / "runtime"
        if runtime.is_dir():
            for item in runtime.iterdir():
                if item.is_file() and item.suffix.lower() in {".dll", ".pyd", ".exe", ".zip"}:
                    report["copied_engine_files"] += _copy_tree(item, engine / "runtime" / item.name)
        for name in ENGINE_DROP:
            dropped = engine / name
            if dropped.is_file():
                dropped.unlink()
    captures.mkdir(parents=True, exist_ok=True)
    for source in outputs:
        report["sources"].append(str(source))
        manual = source / "manual_captures" if (source / "manual_captures").is_dir() else None
        if manual is not None:
            report["copied_capture_files"] += _copy_tree(manual, captures / "logs_research" / "manual_captures")
        elif source.name == "yysls":
            report["copied_capture_files"] += _copy_tree(source, captures / "imported-yysls" / source.parent.name)
    marker.write_text(json.dumps({
        "schema": "meow.layout-migration/1",
        "at": datetime.now(timezone.utc).isoformat(),
        "engine": str(engine),
        "captures": str(captures),
        "deleted": False,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    report["already"] = False
    return report
