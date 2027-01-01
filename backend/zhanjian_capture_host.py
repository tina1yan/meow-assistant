"""喵喵小助手 · 战鉴抓包后台宿主（无界面）。

由 MeowAssistant 使用战鉴安装目录自带的 runtime/python.exe 启动。
只复用战鉴安装目录里的抓包控制器（PacketRecordingController）和抓包工作进程，
不创建、不显示战鉴的任何 Qt 界面，也不修改任何游戏文件。

命令与状态通过 Meow 数据目录里的两个文件交换：
  zhanjian-backend.cmd   JSON 命令 {id, command: start|stop|quit, at}
  zhanjian-backend.json  宿主状态（每约 1 秒刷新 updatedAt）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
import uuid
from pathlib import Path

SCHEMA = "meow.zhanjian-backend/1"


def atomic_write(path, value):
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    data = json.dumps(value, ensure_ascii=False, indent=1, default=str)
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


def read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def pid_alive(pid):
    """Return True only for a live process id (not a reused stale file)."""
    if type(pid) is not int or pid <= 0:
        return False
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.WaitForSingleObject.restype = ctypes.c_ulong
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == 258  # WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True)
    parser.add_argument("--install", required=True)
    parser.add_argument("--owner-pid", type=int, default=0)
    args = parser.parse_args()
    home = Path(args.home)
    install = Path(args.install)
    home.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(install))

    from yylogs.packet_recording import PacketRecordingController

    status_path = home / "zhanjian-backend.json"
    command_path = home / "zhanjian-backend.cmd"
    pid_path = home / "zhanjian-backend.pid"

    previous = read_json(pid_path)
    if previous and previous.get("pid") != os.getpid() and pid_alive(previous.get("pid")):
        return 0

    # The workspace and the live session pointer must share one root.
    # Keep the publisher's session ownership, locking and shutdown logic.
    class MeowPacketController(PacketRecordingController):
        def _lock_path(self):
            return self.workspace / "logs_research" / "manual_captures" / "active_session.json"

    workspace = home.resolve()
    (workspace / "logs_research" / "manual_captures").mkdir(parents=True, exist_ok=True)
    controller = MeowPacketController(workspace)
    try:
        controller.recover_completed_session()
    except Exception:
        pass
    atomic_write(pid_path, {"pid": os.getpid(), "startedAt": time.time()})

    last_error = ""
    last_command = {}
    pending_quit = False
    quit_deadline = 0.0
    owner_seen_dead = False
    last_status_write = 0.0
    last_state = None

    def current_status():
        try:
            value = dict(controller.poll() or {})
            return value
        except Exception as exc:  # never die from a transient status read
            state = controller.status.get("state", "failed") if isinstance(controller.status, dict) else "failed"
            return {"state": state, "error": str(exc)}

    def publish(status, force=False):
        nonlocal last_status_write, last_state
        now = time.time()
        key = (
            status.get("state"), status.get("folder"), status.get("error"),
            status.get("message"), status.get("encounter_phase"), last_error,
        )
        if not force and key == last_state and now - last_status_write < 1.0:
            return
        atomic_write(status_path, {
            "schema": SCHEMA,
            "pid": os.getpid(),
            "ownerPid": args.owner_pid,
            "install": str(install),
            "workspace": str(workspace),
            "updatedAt": now,
            "state": status.get("state", "idle"),
            "status": status,
            "lastError": last_error or "",
            "lastCommand": last_command,
        })
        last_status_write = now
        last_state = key

    while True:
        if command_path.exists():
            command_doc = read_json(command_path)
            try:
                command_path.unlink()
            except OSError:
                pass
            if command_doc and isinstance(command_doc.get("command"), str):
                at = command_doc.get("at")
                fresh = isinstance(at, (int, float)) and abs(time.time() - at) <= 60
                command = command_doc["command"]
                last_command = {"id": command_doc.get("id", ""), "command": command, "at": at}
                if fresh and command == "start":
                    try:
                        if controller.busy:
                            last_error = ""
                        else:
                            try:
                                controller.recover_completed_session()
                            except Exception:
                                pass
                            controller.start("pve")
                            last_error = ""
                    except Exception as exc:
                        last_error = str(exc) or type(exc).__name__
                elif fresh and command == "stop":
                    try:
                        controller.stop()
                        last_error = ""
                    except Exception as exc:
                        last_error = str(exc) or type(exc).__name__
                elif fresh and command == "quit":
                    pending_quit = True
                    quit_deadline = time.time() + 45
                    try:
                        if controller.busy:
                            controller.stop()
                    except Exception:
                        pass
                publish(current_status(), force=True)

        status = current_status()
        if args.owner_pid and not owner_seen_dead and not pid_alive(args.owner_pid):
            owner_seen_dead = True
            pending_quit = True
            quit_deadline = time.time() + 45
            try:
                if controller.busy:
                    controller.stop()
            except Exception:
                pass

        publish(status)

        if pending_quit and not controller.busy:
            break
        if pending_quit and time.time() > quit_deadline:
            break
        time.sleep(0.35)

    try:
        current = read_json(pid_path)
        if current and current.get("pid") == os.getpid():
            pid_path.unlink()
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        home_arg = None
        for index, value in enumerate(sys.argv):
            if value == "--home" and index + 1 < len(sys.argv):
                home_arg = sys.argv[index + 1]
        if home_arg:
            try:
                log_path = Path(home_arg) / "zhanjian-backend.log"
                with open(log_path, "a", encoding="utf-8") as stream:
                    stream.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
            except OSError:
                pass
        raise SystemExit(1)
