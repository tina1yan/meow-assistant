"""采集档案状态核对。

`controller_status.json` 是采集进程写出的派生状态。进程被强制结束（任务管理器、
系统重启、外壳崩溃）时最后一次写入会停在 preparing/recording/stopping，档案
列表就会一直显示「记录中」。这里只在确认没有存活 UI 持有会话锁、采集进程也已
退出时，把遗留状态收敛为「已中断」；不伪造清理证据，不删除任何原始数据。
"""
from datetime import datetime
import os
from pathlib import Path

from yylogs.manual_recording import (atomic_json, process_identity,
                                     published_worker_alive, read_json)

ACTIVE_STATES = ("preparing", "recording", "stopping")


def _shared_capture_base():
    return (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
            / "战鉴/logs_research/manual_captures")


def _path_key(path):
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def active_ui_folders(base):
    """返回仍被存活的外壳进程持锁的会话目录。

    源版锁在数据目录，安装版锁在 LOCALAPPDATA；两处都看，去重。
    读锁失败或进程身份无法核验时按「仍存活」处理，宁可暂时保留原状也不误判。
    """
    folders = set()
    paths = [Path(base) / "active_session.json",
             _shared_capture_base() / "active_session.json"]
    seen = set()
    for path in paths:
        key = _path_key(path)
        if key in seen:
            continue
        seen.add(key)
        try:
            lock = read_json(path)
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(lock, dict):
            continue
        folder = lock.get("folder")
        if not isinstance(folder, str) or not folder:
            continue
        owner = lock.get("owner_ui_pid")
        if not isinstance(owner, int) or isinstance(owner, bool) or owner <= 0:
            continue
        try:
            alive = process_identity(owner) is not None
        except OSError:
            alive = True
        if alive:
            folders.add(_path_key(Path(folder)))
    return folders


def _worker_exited(folder, status):
    """True/False 为核实结果；None 表示无法核验（按仍在运行处理）。"""
    try:
        alive = published_worker_alive(folder)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if alive is not None:
        return not alive
    if status.get("backend") == "packet":
        # packet worker 一定先写 worker_identity.json 再发布 preparing/recording。
        # 没有身份文件且也没有存活 UI 锁，说明它从未启动或身份文件已缺失。
        if not (folder / "worker_identity.json").exists():
            return True
        return None
    claim = folder / "worker.claim"
    try:
        if claim.is_file():
            pid = int(claim.read_text("utf-8-sig").strip())
            return process_identity(pid) is None
    except (OSError, ValueError, TypeError):
        return None
    return True


def reconcile_session(folder, *, live_ui_folders=None):
    """读取并修正单个会话的 controller_status。

    返回修正后的状态字典（读不到返回空字典）。只有状态处于活动态且确认
    没有存活 UI 锁和采集进程时才落盘为 failed，并带 interrupted 标记；
    cleanup_verified 等清理证据原样保留，不制造可删除资格。
    """
    folder = Path(folder)
    try:
        status = read_json(folder / "controller_status.json")
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(status, dict):
        return {}
    state = status.get("state")
    if state not in ACTIVE_STATES:
        return status
    if live_ui_folders and _path_key(folder) in live_ui_folders:
        return status
    if not _worker_exited(folder, status):
        return status
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    updated = {
        **status,
        "previous_state": state,
        "state": "failed",
        "interrupted": True,
        "interrupted_reason": "采集进程异常退出，会话未正常收尾",
        "message": "采集已中断",
        "detail": "采集进程已退出；已保留原始日志和已保存的战斗记录。",
        "encounter_phase": "interrupted",
        "reconciled_at": now,
    }
    if not updated.get("error"):
        updated["error"] = "采集进程异常退出，会话未正常收尾"
    try:
        atomic_json(folder / "controller_status.json", updated)
    except OSError:
        # 落盘失败不阻塞界面显示，本次刷新仍按修正后的状态展示。
        pass
    return updated