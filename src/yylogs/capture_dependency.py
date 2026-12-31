"""Collection archives are the source of battle records.

A battle record saved from a local capture archive belongs to that archive.
Deleting the archive removes its dependent battle records as well.  Links are
stored in ``record_meta.json`` (which is outside the immutable record
manifest), and old records are also matched from capture-side record lists and
the packet session identity so existing captures keep working.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from yylogs.manual_recording import atomic_json

RECORD_ID_PATTERN = re.compile(r"^battle_[0-9a-f]{24}$")
_SESSION_ID = re.compile(r"^[0-9A-Za-z_-]{1,128}$")
_SNAPSHOT_SESSION = re.compile(r'"session"\s*:\s*"([0-9A-Za-z_-]{1,128})"')


def record_store(workspace) -> Path:
    return Path(workspace).resolve() / "logs_research" / "yylogs_imported" / "battles"


def _preferences_path(workspace) -> Path:
    return Path(workspace).resolve() / "logs_research" / "yylogs_imported" / "record_preferences.json"


def capture_archive_for_capture_path(path):
    """Return the ``manual_captures/<session>`` archive containing *path*."""
    try:
        current = Path(path).resolve()
    except OSError:
        return None
    for parent in (current, *current.parents):
        if parent.parent.name == "manual_captures":
            return parent
    return None


def _read_object(path: Path, *, limit: int = 2 * 1024 * 1024) -> dict:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return {}
        value = json.loads(path.read_text("utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _read_meta(folder: Path) -> dict:
    return _read_object(folder / "record_meta.json", limit=64 * 1024)


def link_record_to_capture(record_folder, capture_folder) -> bool:
    """Persist the source archive on a saved battle record (best effort)."""
    try:
        folder = Path(record_folder)
        archive = Path(capture_folder).resolve()
        if (folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction())
                or not folder.is_dir()):
            return False
        meta = _read_meta(folder)
        if meta.get("capture_archive") == str(archive):
            return False
        meta["capture_archive"] = str(archive)
        atomic_json(folder / "record_meta.json", meta)
        return True
    except (OSError, ValueError, TypeError):
        # Linking must never break the capture/import path.
        return False


def _record_ids_from_list(value) -> set[str]:
    ids = set()
    if not isinstance(value, list):
        return ids
    for item in value:
        if isinstance(item, str) and RECORD_ID_PATTERN.fullmatch(item):
            ids.add(item)
        elif isinstance(item, dict):
            candidate = item.get("record_id")
            if isinstance(candidate, str) and RECORD_ID_PATTERN.fullmatch(candidate):
                ids.add(candidate)
    return ids


def _capture_record_ids(capture_folder: Path) -> set[str]:
    ids: set[str] = set()
    for filename in ("packet_records.json", "packet_capture_result.json", "capture_result.json"):
        value = _read_object(capture_folder / filename)
        ids.update(_record_ids_from_list(value.get("record_ids")))
    rounds = _read_object(capture_folder / "packet_rounds.json").get("rounds")
    ids.update(_record_ids_from_list(rounds))
    for filename in ("controller_status.json", "capture_state.json"):
        value = _read_object(capture_folder / filename)
        ids.update(_record_ids_from_list(value.get("record_ids")))
        ids.update(_record_ids_from_list(value.get("deferred_record_ids")))
    return ids


def _packet_session_ids(capture_folder: Path) -> set[str]:
    sessions = capture_folder / "packet" / "sessions"
    if not sessions.is_dir() or sessions.is_symlink():
        return set()
    ids = set()
    try:
        for entry in sessions.iterdir():
            if (entry.is_dir() and not entry.is_symlink()
                    and _SESSION_ID.fullmatch(entry.name)):
                ids.add(entry.name)
    except OSError:
        return set()
    return ids


def _snapshot_session(folder: Path) -> str | None:
    path = folder / "packet_snapshot.json"
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as handle:
            prefix = handle.read(4096).decode("utf-8", "ignore")
    except OSError:
        return None
    match = _SNAPSHOT_SESSION.search(prefix)
    return match.group(1) if match else None


def _meta_links_to(meta: dict, archive: Path) -> bool:
    value = meta.get("capture_archive")
    if not isinstance(value, str) or not value:
        return False
    try:
        return Path(value).resolve() == archive
    except OSError:
        return value == str(archive)


def linked_battle_ids(workspace, capture_folder) -> list[str]:
    """Return existing battle records that belong to *capture_folder*."""
    store = record_store(workspace)
    if not store.is_dir() or store.is_symlink():
        return []
    archive = Path(capture_folder).resolve()
    ids = _capture_record_ids(archive)
    sessions = _packet_session_ids(archive)
    try:
        entries = list(store.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not RECORD_ID_PATTERN.fullmatch(entry.name):
            continue
        try:
            if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()) or not entry.is_dir():
                continue
        except OSError:
            continue
        if entry.name in ids:
            continue
        if _meta_links_to(_read_meta(entry), archive):
            ids.add(entry.name)
            continue
        if sessions and _snapshot_session(entry) in sessions:
            ids.add(entry.name)
    return sorted(entry_id for entry_id in ids if (store / entry_id).is_dir())


def remove_record_preferences(workspace, record_ids) -> None:
    ids = set(record_ids)
    if not ids:
        return
    path = _preferences_path(workspace)
    if not path.is_file() or path.is_symlink():
        return
    preferences = _read_object(path)
    changed = False
    for record_id in ids:
        if record_id in preferences:
            preferences.pop(record_id, None)
            changed = True
    if changed:
        try:
            atomic_json(path, preferences)
        except OSError:
            pass


def delete_linked_battle_records(workspace, capture_folder) -> list[str]:
    """Delete battle records owned by *capture_folder*; return deleted ids."""
    from yylogs.battle_records import delete_record

    store = record_store(workspace)
    deleted = []
    for record_id in linked_battle_ids(workspace, capture_folder):
        folder = store / record_id
        if not folder.is_dir():
            continue
        delete_record(folder, store)
        deleted.append(record_id)
    remove_record_preferences(workspace, deleted)
    return deleted