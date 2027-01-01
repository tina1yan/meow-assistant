"""Read mechanic events from the common live capture directory.

The alert layer uses this reader only. It does not know which collector
wrote the files.
"""
from __future__ import annotations

import json
from pathlib import Path

from yylogs.saved_events import SavedEvents

KINDS = {
    "action": "action-events",
    "buff": "buff-events",
    "encounter": "encounter-events",
}


def _battle_events(capture: Path):
    root = capture / "battles"
    if not root.is_dir() or root.is_symlink():
        return None
    found = []
    try:
        for folder in root.iterdir():
            events = folder / "events"
            if folder.is_symlink() or not events.is_dir() or events.is_symlink():
                continue
            found.append(events)
    except OSError:
        return None
    if not found:
        return None
    found.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    return found[0]


def read_live_events(capture, kind, *, limit=4000):
    stem = KINDS.get(kind)
    if stem is None:
        raise ValueError(kind)
    capture = Path(capture)
    events = _battle_events(capture)
    if events is None:
        return []
    plain = events / (stem + ".jsonl")
    packed = events / (stem + ".jsonl.ylz")
    rows = []
    if plain.is_file() and not plain.is_symlink():
        text = plain.read_text(encoding="utf-8")
        lines = text.splitlines()
    elif packed.is_file() and not packed.is_symlink():
        data = packed.read_bytes()
        lines = []
        for _, payload in SavedEvents._decode_ylz_frames(data, 0, len(data)):
            lines.extend(payload.decode("utf-8").splitlines())
    else:
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
        if len(rows) >= limit:
            break
    return rows
