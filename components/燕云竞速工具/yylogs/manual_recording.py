"""User-operated capture lifecycle. UI imports never attach to the game.

A separate bounded worker owns instrumentation; cooperative stop files keep
cleanup inside that worker. No force-kill, auto-retry, or stale PID templates.
"""
from datetime import datetime
from pathlib import Path
import ctypes
import json
import os
import subprocess
import sys
import time
from uuid import uuid4

TERMINAL=("saved","failed","cleanup_unverified","worker_lost")

def read_json(path):
    path=Path(path)
    if not path.exists():return None
    if path.stat().st_size>2*1024*1024:raise ValueError("capture status file too large")
    return json.loads(path.read_text(encoding="utf-8-sig"))

def atomic_json(path,value):
    path=Path(path)
    temporary=path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x",encoding="utf-8") as stream:
            json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
            stream.flush();os.fsync(stream.fileno())
        for attempt,delay in enumerate((0.05,0.1,0.2,0.3)):
            try:
                os.replace(temporary,path)
                break
            except OSError as exc:
                if getattr(exc,"winerror",None) not in (5,32) or attempt==3:raise
                time.sleep(delay)
    finally:
        temporary.unlink(missing_ok=True)

def state_from_files(folder):
    """Armed.json is historic acknowledgement, never a current-state flag."""
    folder=Path(folder)
    controller=read_json(folder/"controller_status.json") or {}
    if controller.get('backend') == 'packet':
        result=read_json(folder/'packet_capture_result.json') or {}
        if (result.get('schema') == 'yylogs.packet-result/1'
                and result.get('backend') == 'packet'
                and result.get('cleanup_verified') is True
                and result.get('status') in ('saved', 'failed')):
            # Final evidence survives even if the derived controller status
            # remained write-locked. Controller.poll still verifies worker exit.
            return {**controller, **result, 'folder':str(folder),
                    'state':'failed' if result.get('error') else result['status']}
    if controller.get("state") in TERMINAL:return controller
    if controller.get('backend')=='packet' and controller.get('state') in ('preparing','recording','stopping'):
        if (folder/'stop.request').exists():
            return {**controller,'state':'stopping'}
        return controller
    result=read_json(folder/"capture_result.json")
    current=read_json(folder/"capture_state.json") or {}
    ack=read_json(folder/"armed.json") or {}
    if result:
        mounted=result.get("hook_mounted") is True or result.get("hook_start_attempted") is True
        clean=all(result.get(k) is True for k in ("script_unloaded","session_detached","cleanup_verified"))
        status="saved" if clean and result.get("status")=="manual_self_buff_capture_stopped" else ("cleanup_unverified" if mounted and not clean else "failed")
        return {"state":status,"cleanup_verified":clean or (result.get("hook_mounted") is False and result.get("hook_start_attempted") is not True),"error":result.get("error"),"result_status":result.get("status"),"folder":str(folder)}
    if (folder/"stop.request").exists():return {"state":"stopping","folder":str(folder)}
    if current.get('phase')=='settlement_wait' and current.get('active') is True:
        return {'state':'recording','folder':str(folder),'encounter_phase':'settlement_wait',
                'settlement_wait':True,'armed_verified':True}
    if current.get("phase")=="armed" and current.get("active") is True and ack.get("armed") is True:
        encounter=read_json(folder/"encounter_status.json")
        if encounter:
            phase=encounter.get("phase")
            if phase in ("preparing","waiting_for_buff_arm"):return {"state":"preparing","folder":str(folder),"encounter_phase":phase}
            if phase in ("boss_death_observed","failed"):return {"state":"stopping","folder":str(folder),"encounter_phase":phase,"boundary_error":encounter.get("error")}
            if phase not in ("waiting_for_pull","in_combat","target_unavailable"):return {"state":"preparing","folder":str(folder)}
            return {"state":"recording","folder":str(folder),"armed_verified":True,"encounter_phase":phase,"boundary_warning":encounter.get("warning"),"manual_stop_required":encounter.get("manual_stop_required",False),"boss_target":encounter.get("target_id"),"combat_start":encounter.get("start"),"own_entity_id":encounter.get("own_entity_id"),"dungeon_sid":encounter.get("dungeon_sid"),"automatic_death_validated":encounter.get("automatic_death_validated")}
        return {"state":"recording","folder":str(folder),"armed_verified":True}
    return {"state":"preparing","folder":str(folder)}

def process_identity(pid):
    """Query identity only. Never read/write process memory or terminate it.

    None means a confirmed absent PID; access errors remain unknown exceptions.
    """
    from ctypes import wintypes as w
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.GetProcessTimes.argtypes=[w.HANDLE,*([ctypes.POINTER(w.FILETIME)]*4)];k.GetProcessTimes.restype=w.BOOL
    k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,ctypes.POINTER(w.DWORD)];k.QueryFullProcessImageNameW.restype=w.BOOL
    k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
    k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];k.WaitForSingleObject.restype=w.DWORD
    handle=k.OpenProcess(0x101000,False,int(pid))
    if not handle:
        error=ctypes.get_last_error()
        if error==87:return None
        raise ctypes.WinError(error)
    try:
        if k.WaitForSingleObject(handle,0)==0:return None
        times=[w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle,*map(ctypes.byref,times)):
            error=ctypes.get_last_error()
            if k.WaitForSingleObject(handle,0)==0:return None
            raise ctypes.WinError(error)
        buf=ctypes.create_unicode_buffer(32768);size=w.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(handle,0,buf,ctypes.byref(size)):
            error=ctypes.get_last_error()
            if k.WaitForSingleObject(handle,0)==0:return None
            raise ctypes.WinError(error)
        return {"pid":int(pid),"creation_filetime":str((times[0].dwHighDateTime<<32)|times[0].dwLowDateTime),"image":buf.value}
    finally:k.CloseHandle(handle)

def published_worker_alive(folder):
    """A shell/venv launcher is not the worker. Bind PID + birth + image."""
    identity=read_json(Path(folder)/"worker_identity.json")
    if not identity:return None
    if identity.get("session_id")!=Path(folder).name:raise ValueError("worker_identity_session_mismatch")
    actual=process_identity(identity["pid"])
    if actual is None:return False
    return actual=={k:identity[k] for k in ("pid","creation_filetime","image")}

class WindowsWorkerLauncher:
    """Launch hidden on request; elevate worker only when needed, never the UI."""
    def __init__(self):self.process=None;self.handle=None;self.launch_started=False
    def launch(self,python,worker,folder):
        if os.name!="nt":raise OSError("manual game capture requires Windows")
        args=[str(worker),"--session",str(folder)]
        if ctypes.windll.shell32.IsUserAnAdmin():
            # Some elevated packaged launches fail while Python opens the
            # relative Windows device name ``nul`` for subprocess.DEVNULL.
            # Use an EOF pipe for stdin and a per-session log for worker output
            # so launch does not depend on that device being resolvable.
            output_path=Path(folder)/"worker-launch.log"
            with output_path.open("ab",buffering=0) as output:
                self.process=subprocess.Popen([str(python),*args],creationflags=subprocess.CREATE_NO_WINDOW,
                    stdin=subprocess.PIPE,stdout=output,stderr=subprocess.STDOUT)
            self.launch_started=True
            if self.process.stdin is not None:self.process.stdin.close()
            return
        from ctypes import wintypes as w
        class Info(ctypes.Structure):
            _fields_=[("cbSize",w.DWORD),("fMask",ctypes.c_ulong),("hwnd",w.HWND),("lpVerb",w.LPCWSTR),("lpFile",w.LPCWSTR),("lpParameters",w.LPCWSTR),("lpDirectory",w.LPCWSTR),("nShow",ctypes.c_int),("hInstApp",w.HINSTANCE),("lpIDList",ctypes.c_void_p),("lpClass",w.LPCWSTR),("hkeyClass",w.HKEY),("dwHotKey",w.DWORD),("hIcon",w.HANDLE),("hProcess",w.HANDLE)]
        info=Info();info.cbSize=ctypes.sizeof(info);info.fMask=0x40|0x400;info.lpVerb="runas";info.lpFile=str(python);info.lpParameters=subprocess.list2cmdline(args);info.lpDirectory=str(worker.parent.parent);info.nShow=0
        api=ctypes.WinDLL("shell32",use_last_error=True);api.ShellExecuteExW.argtypes=[ctypes.POINTER(Info)];api.ShellExecuteExW.restype=w.BOOL
        if not api.ShellExecuteExW(ctypes.byref(info)):
            code=ctypes.get_last_error()
            raise OSError(code,"管理员申请被取消或启动失败" if code==1223 else "无法启动采集进程")
        self.launch_started=True
        if not info.hProcess:raise OSError("worker launch returned no process handle")
        self.handle=info.hProcess
    def alive(self):
        if self.process is not None:return self.process.poll() is None
        if self.handle:
            k=ctypes.WinDLL("kernel32",use_last_error=True);k.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_ulong];k.WaitForSingleObject.restype=ctypes.c_ulong
            return k.WaitForSingleObject(self.handle,0)==258
        return False
    def worker_alive(self,folder):
        return published_worker_alive(folder)
    def close(self):
        if self.handle:
            k=ctypes.WinDLL("kernel32",use_last_error=True);k.CloseHandle.argtypes=[ctypes.c_void_p];k.CloseHandle(self.handle);self.handle=None

class ManualRecordingController:
    def __init__(self,workspace,launcher_factory=WindowsWorkerLauncher):
        self.workspace=Path(workspace).resolve() if workspace else None
        self.launcher_factory=launcher_factory;self.launcher=None;self.folder=None;self.started_at=None;self.status={"state":"idle"};self.finalized=False;self.last_heartbeat=0;self.launcher_dead_since=None;self.launch_pending=False;self.verification_error_since=None
    @property
    def busy(self):return self.status["state"] in ("preparing","recording","stopping")
    def requirements(self):
        from yylogs.runtime_paths import capture_runtime
        python,worker=capture_runtime(self.workspace)
        if not python.is_file() or not worker.is_file():raise ValueError("缺少采集工作进程或 Python 环境")
        return python,worker
    def start(self,mode,*,damage_probe_seconds=None):
        if self.busy or self.status["state"] in ("cleanup_unverified","worker_lost"):raise ValueError("当前采集未完成清理，禁止重复启动")
        if mode not in ("pve","training"):raise ValueError("invalid capture mode")
        if damage_probe_seconds is not None and (mode!="pve" or type(damage_probe_seconds) is not int or not 1<=damage_probe_seconds<=30):raise ValueError("bounded_pve_damage_probe_required")
        python,worker=self.requirements()
        base=self.workspace/"logs_research/manual_captures";base.mkdir(parents=True,exist_ok=True)
        # One cross-instance lock. Stale locks fail closed, not automatic takeover.
        lock=base/"active_session.json"
        folder=base/(datetime.now().strftime("%Y%m%d_%H%M%S")+"_"+uuid4().hex[:8])
        try:
            with lock.open("x",encoding="utf-8") as stream:json.dump({"folder":str(folder),"owner_ui_pid":os.getpid()},stream)
        except FileExistsError:raise ValueError("已有采集会话或未核验的清理记录；不能重复挂载 Hook") from None
        try:
            folder.mkdir();self.folder=folder;self.started_at=time.monotonic();self.finalized=False;self.launcher_dead_since=None;self.verification_error_since=None
            atomic_json(folder/"request.json",{"schema":"yylogs.manual-capture/1","session_id":folder.name,"mode":mode,"maximum_seconds":600,"requested_at":datetime.now().astimezone().isoformat(),"initiated_by_user":True,"capture_channels":["self_buff_native","self_buff_display"],"gameplay_fields_modified":False,"automatic_retry":False})
            if mode=="pve" and damage_probe_seconds is None:
                request=read_json(folder/"request.json")
                request.update(joint_manual_capture=True,damage_battle_seconds=600,wait_for_pull_seconds=120,
                    observe_settlement_panel=True,settlement_postcombat_seconds=90,
                    capture_channels=["self_buff_native","self_buff_display","boss_sampled","damage_candidates_bounded","settlement_panel"])
                atomic_json(folder/"request.json",request)
            if damage_probe_seconds is not None:
                request=read_json(folder/"request.json")
                request.update(damage_probe_seconds=damage_probe_seconds,capture_channels=["self_buff_native","self_buff_display","boss_sampled","damage_candidates_bounded"])
                atomic_json(folder/"request.json",request)
            (folder/"ui.heartbeat").touch()
            self.last_heartbeat=time.monotonic()
            self.launcher=self.launcher_factory();self.status={"state":"preparing","folder":str(folder)}
            self.launch_pending=True
            try:self.launcher.launch(python,worker,folder)
            finally:self.launch_pending=False
        except Exception:
            uncertain=bool(getattr(self.launcher,"launch_started",False))
            self.status={"state":"worker_lost" if uncertain else "failed","error":"启动返回异常；清理未核验" if uncertain else "管理员申请取消或启动未完成；未挂载 Hook"}
            self.finalized=not uncertain
            if not uncertain:
                if self.launcher:self.launcher.close()
                self._release_lock()
            raise
        return folder
    def stop(self):
        if not self.busy:return
        (self.folder/"stop.request").touch(exist_ok=True)
        self.status={"state":"stopping","folder":str(self.folder)}
    def _release_lock(self):
        if not self.workspace:return
        lock=self.workspace/"logs_research/manual_captures/active_session.json"
        data=read_json(lock)
        if data and self.folder and data.get("folder")==str(self.folder):lock.unlink()
    def poll(self):
        if not self.folder or self.finalized:return self.status
        # Keep the UI watchdog alive during launcher -> actual-worker handoff.
        # After an unverified loss let the worker watchdog stop it, but continue
        # reading late cleanup results instead of freezing this state forever.
        if self.status["state"]!="worker_lost" and time.monotonic()-self.last_heartbeat>=1:
            try:(self.folder/"ui.heartbeat").touch();self.last_heartbeat=time.monotonic()
            except OSError:pass
        # ShellExecuteEx/UAC can pump Qt timer messages before returning its
        # process handle. Do not classify that reentrant poll as a dead worker.
        if self.launch_pending:
            return self.status
        try:
            state=state_from_files(self.folder)
            launcher_alive=self.launcher.alive() if self.launcher else False
            worker_alive=self.launcher.worker_alive(self.folder) if self.launcher and hasattr(self.launcher,"worker_alive") else None
        except (OSError,ValueError,KeyError,TypeError) as exc:
            # Process exit and atomic file replacement can race this poll. Keep
            # ownership and heartbeat during a short verification retry window.
            if self.verification_error_since is None:self.verification_error_since=time.monotonic()
            if time.monotonic()-self.verification_error_since>=2:
                self.status={"state":"worker_lost","folder":str(self.folder),"error":"采集进程身份无法核验；保留锁并等待清理结果","verification_error":str(exc)}
            return self.status
        self.verification_error_since=None
        alive=launcher_alive or worker_alive is True
        if alive:
            self.launcher_dead_since=None
            if state["state"] in TERMINAL:state={"state":"stopping","folder":str(self.folder)}
        elif state["state"] in TERMINAL:
            self.finalized=state["state"] in ("saved","failed") and state.get("cleanup_verified") is True
            if self.finalized:self._release_lock()
            if self.launcher:self.launcher.close()
        else:
            if self.launcher_dead_since is None:self.launcher_dead_since=time.monotonic()
            if worker_alive is None and time.monotonic()-self.launcher_dead_since<8:
                state={"state":"preparing","folder":str(self.folder),"worker_handoff_pending":True}
            else:state={"state":"worker_lost","error":"采集进程异常退出；清理未核验，请勿再次采集","folder":str(self.folder)}
        self.status=state
        return state

    def recover_completed_session(self):
        """Offline recovery only: terminal evidence plus dead UI/worker required.

        Never take over a live owner, restart instrumentation or clear other locks.
        Original capture journals/results are immutable.
        """
        if not self.workspace or self.folder:return False
        base=self.workspace/"logs_research/manual_captures"
        lock=read_json(base/"active_session.json")
        if not lock:return False
        folder=Path(lock["folder"]).resolve()
        if folder.parent!=base.resolve():return False
        try:
            if process_identity(lock["owner_ui_pid"]) is not None:return False
            pid=int((folder/"worker.claim").read_text("utf-8"))
            if process_identity(pid) is not None:return False
            result=read_json(folder/"capture_result.json") or {}
            current=read_json(folder/"capture_state.json") or {}
            state=state_from_files(folder)
            if state.get("state")!="saved" or not all(result.get(k) is True for k in ("script_unloaded","session_detached","cleanup_verified")):return False
            if result.get("agent_stop",{}).get("hook_detached") is not True or result.get("background_collection_active") is not False:return False
            if current.get("active") is not False or current.get("phase")!="finished":return False
            if read_json(base/"active_session.json")!=lock:return False
            atomic_json(folder/"ui_recovery.json",{"recovered_at":datetime.now().astimezone().isoformat(),"prior_lock":lock,"worker_absent":True,"prior_ui_absent":True,"cleanup_evidence_verified":True,"game_process_access":False,"new_capture_started":False})
            self.folder=folder;self.status=state;self.finalized=True;self._release_lock()
            return True
        except (OSError,ValueError,KeyError,TypeError):return False
