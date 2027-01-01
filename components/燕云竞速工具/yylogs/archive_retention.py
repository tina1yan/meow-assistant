"""采集档案保留策略与批量清理。

只清理 current workspace 的 ``logs_research/manual_captures`` 下通过
``validate_deletion`` 核验的采集目录。战斗记录依赖采集档案：手动确认清理时
会连同关联战斗记录一起删除；自动过期清理会跳过仍有关联战斗记录的采集档案。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from yylogs.capture_delete import (
    _delete_validated_capture,
    validate_deletion,
)

RETENTION_DAYS = 7


def capture_base(workspace) -> Path:
    return Path(workspace) / 'logs_research' / 'manual_captures'


def capture_started_at(folder) -> datetime | None:
    """采集目录名以本地时间 ``YYYYMMDD_HHMMSS_...`` 开头，与档案列表显示一致。"""
    try:
        return datetime.strptime(Path(folder).name[:15], '%Y%m%d_%H%M%S')
    except (TypeError, ValueError):
        return None


def _is_plain_dir(folder: Path) -> bool:
    try:
        return folder.is_dir() and not folder.is_symlink() and not folder.is_junction()
    except OSError:
        return False


def list_capture_folders(workspace) -> list[Path]:
    """列出所有采集会话目录（新的在前）。无效/链接目录不会被列出。"""
    base = capture_base(workspace)
    if not base.is_dir():
        return []
    try:
        entries = sorted(base.iterdir(), key=lambda item: item.name, reverse=True)
    except OSError:
        return []
    return [folder for folder in entries if _is_plain_dir(folder)]


def expired_capture_folders(workspace, *, days: int = RETENTION_DAYS,
                            now: datetime | None = None) -> list[Path]:
    """返回开始时间早于 ``days`` 天前的采集会话目录（按时间从旧到新）。"""
    cutoff = (now or datetime.now()) - timedelta(days=days)
    expired = []
    for folder in list_capture_folders(workspace):
        started = capture_started_at(folder)
        if started is not None and started < cutoff:
            expired.append(folder)
    return sorted(expired, key=lambda item: item.name)


def cleanup_captures(workspace, folders, *, progress=None, stop_event=None,
                     cascade_records=True) -> dict:
    """核验并删除给定采集目录；不可核验的跳过，关联动作先保留。

    ``cascade_records=False`` 用于后台自动过期清理：仍关联战斗记录的采集
    档案会跳过，避免静默删除伤害分析数据。
    """
    progress = progress or (lambda _message: None)
    stop_event = stop_event or (lambda: False)
    result = {
        'deleted': [],
        'skipped': [],
        'failed': [],
        'battle_records_deleted': 0,
        'error': None,
        'interrupted': False,
    }
    folders = [Path(folder) for folder in folders]
    if not folders:
        return result
    from yylogs.capture_dependency import linked_battle_ids
    eligible = []
    total = len(folders)
    for index, folder in enumerate(folders, 1):
        if stop_event():
            result['interrupted'] = True
            return result
        progress(f'正在核验采集档案（{index}/{total}）…')
        try:
            validate_deletion(workspace, folder)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result['skipped'].append((folder, str(exc) or type(exc).__name__))
            continue
        if not cascade_records and linked_battle_ids(workspace, folder):
            result['skipped'].append((folder, '包含已保存的战斗记录，等待手动删除采集档案'))
            continue
        eligible.append(folder)

    if not eligible:
        return result

    progress('正在保留关联动作数据…')
    try:
        from yylogs.packet_action_archive import retain_actions_before_batch_delete
        retain_actions_before_batch_delete(workspace, eligible)
    except Exception as exc:  # noqa: BLE001 - 保留失败时绝不继续删原始采集
        result['error'] = str(exc) or type(exc).__name__
        return result

    total = len(eligible)
    for index, folder in enumerate(eligible, 1):
        if stop_event():
            result['interrupted'] = True
            break
        progress(f'正在清理采集档案（{index}/{total}）…')
        try:
            validate_deletion(workspace, folder, verify_tree=False)
            linked = linked_battle_ids(workspace, folder) if cascade_records else []
            _delete_validated_capture(workspace, folder)
            result['battle_records_deleted'] += len(linked)
            result['deleted'].append(folder)
        except Exception as exc:  # noqa: BLE001 - 单个目录失败不阻断其余旧档案清理
            result['failed'].append((folder, str(exc) or type(exc).__name__))
            continue
    return result


class ArchiveCleanupWorker(QThread):
    """后台核验并删除采集目录，供自动保留策略和设置页「清理全部」共用。"""

    progress = Signal(str)
    completed = Signal(object)

    def __init__(self, workspace, folders, parent=None, *, exclude=(),
                 cascade_records=False):
        super().__init__(parent)
        self.workspace = Path(workspace)
        self.folders = tuple(Path(folder) for folder in folders)
        self.cascade_records = bool(cascade_records)
        self.exclude = set()
        for folder in exclude or ():
            try:
                self.exclude.add(Path(folder).resolve())
            except OSError:
                pass
        self.result = None

    def run(self):
        try:
            folders = []
            for folder in self.folders:
                try:
                    if folder.resolve() in self.exclude:
                        continue
                except OSError:
                    pass
                folders.append(folder)
            result = cleanup_captures(
                self.workspace,
                folders,
                progress=self.progress.emit,
                stop_event=self.isInterruptionRequested,
                cascade_records=self.cascade_records,
            )
        except Exception as exc:  # noqa: BLE001 - 线程内异常必须转成结果回传
            result = {
                'deleted': [],
                'skipped': [],
                'failed': [],
                'battle_records_deleted': 0,
                'error': str(exc) or type(exc).__name__,
                'interrupted': False,
            }
        self.result = result
        self.completed.emit(result)