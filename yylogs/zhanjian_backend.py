"""喵喵小助手 → 战鉴抓包后台 的本地控制客户端。

战鉴只承担数据采集：使用其已安装的 runtime/python.exe 运行无界面宿主
（backend/zhanjian_capture_host.py），宿主调用战鉴自带的 PacketRecordingController
启动抓包工作进程并写入原本的实时输出；喵喵继续通过 combat_source.py 读取。
本模块只做本机文件/进程控制，不联网、不访问游戏。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

SCHEMA = "meow.zhanjian-backend/1"
_last_spawn = 0.0
_install_cache = None


def _local_app_data():
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))


def home():
    return _local_app_data() / "MeowAssistant"


def _app_root():
    return Path(__file__).resolve().parents[1]


def host_script():
    return _app_root() / "backend" / "zhanjian_capture_host.py"


def status_path():
    return home() / "zhanjian-backend.json"


def command_path():
    return home() / "zhanjian-backend.cmd"


def pid_path():
    return home() / "zhanjian-backend.pid"


def log_path():
    return home() / "zhanjian-backend.log"


def atomic_write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    data = json.dumps(value, ensure_ascii=False, indent=1)
    try:
        with open(temporary, "w", encoding="utf-8") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt, delay in enumerate((0.03, 0.06, 0.12, 0.2, 0.3)):
            try:
                os.replace(temporary, path)
                break
            except OSError:
                if attempt == 4:
                    raise
                time.sleep(delay)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def _read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def pid_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.WaitForSingleObject.restype = ctypes.c_ulong
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(0x00100000, False, pid)
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def _candidate_dir(install):
    if not install or not isinstance(install, str):
        return None
    candidate = Path(install)
    if not candidate.is_dir():
        return None
    marker = _read_json(candidate / "yylogs-install.json")
    if not marker or marker.get("schema") != "yylogs.install/1" or marker.get("backend") != "packet":
        return None
    if not (candidate / "runtime" / "python.exe").is_file():
        return None
    if not (candidate / "scripts" / "run_yylogs_packet_capture.py").is_file():
        return None
    if not (candidate / "scripts" / "run_yylogs_packet_service.py").is_file():
        return None
    return candidate


def find_install():
    """Use only the version selected by the local Meow Assistant launcher."""
    global _install_cache
    if _install_cache is not None and _install_cache.is_dir():
        return _install_cache
    base = _app_root() / "components" / "燕云竞速工具"
    selected = Path(os.environ.get("MEOW_ZHANJIAN_INSTALL") or base)
    if selected != base:
        from yylogs.release_install import selected_folder
        if selected != selected_folder(base):
            selected = base
    for directory in (selected, base):
        found = _candidate_dir(str(directory))
        if found is not None:
            _install_cache = found
            return found
    raise RuntimeError("喵喵的 YYLOGS 采集组件不完整，请在通用设置里检查采集更新。")


def read_status():
    value = _read_json(status_path()) or {}
    updated = value.get("updatedAt")
    fresh = isinstance(updated, (int, float)) and time.time() - updated <= 6.0
    result = dict(value) if value else {}
    result["alive"] = bool(fresh and pid_alive(result.get("pid")))
    return result


def ensure_host():
    """Start the hidden 战鉴 capture host if it is not already running."""
    global _last_spawn
    install = find_install()
    script = host_script()
    if not script.is_file():
        raise RuntimeError("喵喵的采集后台宿主文件缺失：" + str(script))
    status = read_status()
    if status.get("alive"):
        return status
    pid_doc = _read_json(pid_path())
    if pid_doc and pid_alive(pid_doc.get("pid")) and time.time() - float(pid_doc.get("startedAt") or 0) < 30:
        return read_status()
    if time.time() - _last_spawn < 4.0:
        return read_status()
    home().mkdir(parents=True, exist_ok=True)
    log = open(log_path(), "ab", buffering=0)
    try:
        subprocess.Popen(
            [
                str(install / "runtime" / "python.exe"), str(script),
                "--home", str(home()), "--install", str(install),
                "--owner-pid", str(os.getpid()),
            ],
            cwd=str(install),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        )
        _last_spawn = time.time()
    finally:
        log.close()
    return read_status()


def send(command):
    """Queue a command for the host and start it first when necessary."""
    if command not in ("start", "stop", "quit"):
        raise ValueError("未知的采集后台命令")
    ensure_host()
    payload = {"id": uuid.uuid4().hex, "command": command, "at": time.time()}
    atomic_write(command_path(), payload)
    return payload["id"]


def quit_if_running():
    """Ask a live host to stop capture and exit; never spawn one for quitting."""
    status = read_status()
    if status.get("alive"):
        atomic_write(command_path(), {"id": uuid.uuid4().hex, "command": "quit", "at": time.time()})


def external_capture(host_pid=None):
    """Check for competing sessions without using their data as a live source."""
    from yylogs.runtime_paths import capture_directory
    current = capture_directory()
    # Keep the external publisher interlock for installations that still exist.
    for base in (current, *(_local_app_data() / name / "logs_research" / "manual_captures"
                            for name in ("YYLOGS-Packet", "战鉴"))):
        if not base.is_dir():
            continue
        info = _session_owner(base, host_pid)
        if info:
            return info
    return None


def _session_owner(base, host_pid):
    try:
        lock = _read_json(base / "active_session.json")
        if not lock:
            return None
        owner = lock.get("owner_ui_pid")
        if owner == host_pid or not pid_alive(owner):
            return None
        folder = lock.get("folder")
        if not isinstance(folder, str) or not folder:
            return None
        controller = _read_json(Path(folder) / "controller_status.json") or {}
        state = controller.get("state")
        if state in ("preparing", "recording", "stopping"):
            return {"pid": owner, "state": state, "folder": folder,
                    "phase": controller.get("encounter_phase", "")}
    except Exception:
        pass
    return None
