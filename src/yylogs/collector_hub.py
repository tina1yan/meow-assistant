"""Pick a live collector and publish one capture directory for alerts."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

LIVE_FILES = (
    "latest.json",
    "latest-pull.json",
    "identities.json",
    "live-buffs.json",
    "maoniang-mirror.json",
)
EVENT_NAMES = (
    "action-events.jsonl",
    "action-events.jsonl.ylz",
    "buff-events.jsonl",
    "buff-events.jsonl.ylz",
    "encounter-events.jsonl",
    "encounter-events.jsonl.ylz",
    "damage-events.jsonl",
    "damage-events.jsonl.ylz",
)


def choose_live(candidates):
    """Prefer a fresh supported feed, and prefer one that publishes mirror facing."""
    live = [row for row in candidates if row.get("live")]
    if not live:
        return None
    supported = [row for row in live if row.get("supports")]
    pool = supported or live
    mirrored = [row for row in pool if row.get("mirror")]
    pool = mirrored or pool
    pool.sort(key=lambda row: (row.get("stamp") or 0, row.get("name") == "yylogs"), reverse=True)
    return pool[0]


def live_root(workspace):
    return Path(workspace) / "logs_research" / "manual_captures" / "lq-live"


def _copy_file(src: Path, dest: Path):
    if src.is_symlink() or not src.is_file():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_mtime_ns == src.stat().st_mtime_ns and dest.stat().st_size == src.stat().st_size:
        return
    shutil.copyfile(src, dest)


def materialize_live(workspace, source_capture, session):
    """Copy one collector capture into the common YYLOGS-shaped live directory."""
    source_capture = Path(source_capture)
    session = str(session)
    root = live_root(workspace)
    capture = root / "packet" / "sessions" / "live" / "capture"
    capture.mkdir(parents=True, exist_ok=True)
    for name in LIVE_FILES:
        _copy_file(source_capture / name, capture / name)
    src_battles = source_capture / "battles"
    if src_battles.is_dir() and not src_battles.is_symlink():
        for battle in src_battles.iterdir():
            events = battle / "events"
            if battle.is_symlink() or not events.is_dir():
                continue
            dest_events = capture / "battles" / battle.name / "events"
            for name in EVENT_NAMES:
                _copy_file(events / name, dest_events / name)
    latest = capture / "latest.json"
    service = {
        "message": "采集已就绪",
        "latestPath": str(latest.resolve()),
    }
    (root / "packet").mkdir(parents=True, exist_ok=True)
    (root / "packet" / "service.json").write_text(json.dumps(service), encoding="utf-8")
    (root / "controller_status.json").write_text(json.dumps({"state": "recording"}), encoding="utf-8")
    sessions = root.parent
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / "active_session.json").write_text(json.dumps({"folder": str(root.resolve())}), encoding="utf-8")
    return capture


def publish_status(workspace):
    root = live_root(workspace)
    return root if root.is_dir() else None
