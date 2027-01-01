"""Hidden user-requested worker. No attachment when merely imported/tested."""
from pathlib import Path
import argparse
import contextlib
import ctypes
import json
import os
import subprocess
import sys
import traceback
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"scripts")]
from yylogs.runtime_paths import capture_workspace
from yylogs.manual_recording import atomic_json,read_json,process_identity

def discover_game():
    """Fresh identity for the one running client, not yesterday's PID/ticks."""
    if os.name!="nt":raise OSError("Windows required")
    command="[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); @(Get-CimInstance Win32_Process -Filter \"Name='yysls.exe' OR Name='wwm.exe'\" | Select-Object ProcessId,ExecutablePath) | ConvertTo-Json -Compress"
    result=subprocess.run(["powershell","-NoProfile","-Command",command],capture_output=True,encoding="utf-8-sig",timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:raise ValueError("game_process_query_failed")
    rows=json.loads(result.stdout.strip() or "[]")
    if isinstance(rows,dict):rows=[rows]
    if len(rows)!=1:raise ValueError("未找到唯一的燕云游戏进程；请登录游戏并只保留一个客户端")
    pid=rows[0]["ProcessId"]
    from ctypes import wintypes as w
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
    k.GetProcessTimes.argtypes=[w.HANDLE,*([ctypes.POINTER(w.FILETIME)]*4)];k.GetProcessTimes.restype=w.BOOL
    k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,ctypes.POINTER(w.DWORD)];k.QueryFullProcessImageNameW.restype=w.BOOL
    handle=k.OpenProcess(0x1000,False,pid)
    if not handle:raise ctypes.WinError(ctypes.get_last_error())
    try:
        times=[w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle,*map(ctypes.byref,times)):raise ctypes.WinError(ctypes.get_last_error())
        buf=ctypes.create_unicode_buffer(32768);size=w.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(handle,0,buf,ctypes.byref(size)):raise ctypes.WinError(ctypes.get_last_error())
        image=Path(buf.value)
        parents=[x.lower() for x in image.parts[-4:-1]]
        if image.name.lower() not in ("yysls.exe","wwm.exe") or parents[:2]!=["engine","binaries"] or parents[2] not in ("win64r","win64rh"):
            raise ValueError("unexpected_game_image_path")
        ticks=((times[0].dwHighDateTime<<32)|times[0].dwLowDateTime)+504911232000000000
        return {"game_pid":pid,"game_root":str(image.parents[3]),"game_creation_native_utc_ticks":str(ticks)}
    finally:
        if not k.CloseHandle(handle):raise ctypes.WinError(ctypes.get_last_error())

def prepare_joint_damage_context(config,folder,pe):
    """One separately bounded read-only preflight; no Hook and no retry.

    Buff and damage verification cannot share the legacy 2048-read budget.
    Each preflight retains its existing 6-second/128-KiB/2048-read cap and
    independently verifies process identity. The caller must compare scopes.
    """
    import capture_pve_damage_entry as damage
    own=damage.own
    original=own.Session
    own.Session=damage.native.GuardedSession
    def inspect_damage(s,ctx):
        s.report['defer_damage_receiver_body']=True
        return damage.inspect(s,ctx,pe,True,bind_receiver=True)
    try:
        preflight=damage.native.execute_once(config["game_pid"],config["game_root"],
            probe_fn=lambda pid,root:own.collect(pid,root,pe,config,own.identity.load_plan(),
                api=damage.native.CodeAPI(),
                inspector=inspect_damage))
    finally:
        own.Session=original
    atomic_json(Path(folder)/"damage_preflight.json",preflight)
    if preflight.get("status")!=own.SUCCESS:
        from probe_process_readonly import ProbeFailure
        probe=preflight.get("game_probe") or preflight
        operation=probe.get("failed_operation") or preflight.get("status")
        failure=ProbeFailure("damage_preflight_failed",detail="damage_preflight_failed_no_attach:"+str(operation))
        failure.damage_preflight={key:probe.get(key) for key in (
            "status","failed_operation","error_detail","error_type","damage_preflight_stage","damage_preflight_method",
            "read_calls_attempted","requested_bytes","maximum_read_calls","maximum_read_bytes","handle_closed")}
        raise failure
    return preflight["game_probe"]["context"]

def make_inspector(capture,mode,config,folder,boundaries=None):
    config["dynamic_own_entity"]=True
    def inspect(s,ctx,pe,decoder):
        result=capture.lifecycle.inspect_context(s,ctx,pe,decoder,require_pve=mode=="pve",observe_display_status=True,observe_self_state=True)
        scope=result["callback_diagnostic_context"]
        from yylogs.runtime_scope import entity_id
        if ctx is not None and ctx.get("entity_id")!=scope.get("own_entity_id"):
            raise ValueError("runtime_actor_binding_mismatch")
        config["expected_entity_id"]=entity_id(scope.get("own_entity_id"))
        config["dynamic_own_entity"]=False
        if mode=="training":
            # The user explicitly selected training. Bind a freshly observed,
            # separately allowlisted scene; never reuse an old scene identifier.
            training={"kind":"self_buff_training_probe","user_confirmed_location":"training_dummy","dungeon_sid":scope["dungeon_sid"],"space_no":scope["space_no"],"scene_id":scope["scene_id"],"own_entity_id":scope["own_entity_id"]}
            capture.lifecycle.training.validate(training)
            scope.update(training_scope=training,training_verified=True)
            result["lifecycle_preflight"].update(ready=True,self_capture_ready=True,training_verified=True,reason="user_requested_exact_training_scene")
            config["training_scope"]=training
        else:
            if scope.get("pve_verified") is not True:raise ValueError("unsupported_PVE_scene_no_attach")
        if mode=="pve" and boundaries is not None:
            from manual_boss_boundary import ManualBossBoundary
            boundary=ManualBossBoundary(folder,config,scope);boundaries.append(boundary);boundary.prepare()
            if config.get("observe_boss_debuff") is True:
                from boss_buff_event_binding import bind_boss_recipient
                try:
                    bind_boss_recipient(s,ctx,pe,decoder,result,boundary.status.get("target_id"))
                except Exception as exc:
                    # Optional Boss route must not break the verified self channel.
                    result.setdefault("lifecycle_preflight",{})["boss_event_channel"]={"enabled":False,"reason":getattr(exc,"operation",None) or str(exc),"full_coverage_verified":False}
        if config.get("damage_probe_seconds") is not None or config.get("joint_manual_capture") is True:
            if mode!="pve" or not boundaries:raise ValueError("joint_damage_requires_boss_boundary")
            observed=prepare_joint_damage_context(config,folder,pe)
            for key in ("scene_id","dungeon_sid","own_entity_id","G","global_state","seed"):
                if observed.get(key)!=scope.get(key):raise ValueError("joint_damage_context_mismatch_"+key)
            target=boundaries[0].status.get("target_id")
            if not target:raise ValueError("joint_boss_identity_missing")
            config["joint_target_id"]=target
            result["joint_damage_context"]=observed
            atomic_json(folder/"joint_capture_scope.json",{
                "schema":"yylogs.joint-capture-scope/1","session_id":folder.name,
                "game_pid":config["game_pid"],"process_creation_ticks":int(config["game_creation_native_utc_ticks"]),
                "scene_id":scope["scene_id"],"dungeon_sid":scope["dungeon_sid"],
                "own_entity_id":scope["own_entity_id"],"target_id":target,
                "clock":"host_unix_epoch_ms","maximum_seconds":config.get("damage_probe_seconds",config.get("damage_battle_seconds")),
                "wait_for_pull_seconds":config.get("wait_for_pull_seconds",0),"manual_joint_capture":config.get("joint_manual_capture",False),
                "semantics_verified":False,"full_logging_verified":False,"rdps_supported":False})
        settlement_status={'enabled':False,'reason':'not_requested'}
        if config.get('observe_settlement_panel') is True:
            from joint_settlement_channel import prepare_context
            try:
                settlement=prepare_context(config,folder,pe)
                for key in ('scene_id','dungeon_sid','own_entity_id','G','global_state','seed'):
                    if settlement.get(key)!=scope.get(key):raise ValueError('settlement_context_mismatch_'+key)
                result['joint_settlement_context']=settlement
                settlement_status={'enabled':True,'requires_natural_panel_open':True}
            except Exception as exc:
                settlement_status={'enabled':False,'reason':str(exc),'snapshots':0,
                    'hook_start_attempted':False,'script_unloaded':True,'cleanup_verified':True}
                atomic_json(folder/'settlement_status.json',settlement_status)
        result['settlement_channel_status']=settlement_status
        display_preflight=result.get("lifecycle_preflight",{}).get("display_preflight") or {}
        display_available=display_preflight.get("available") is not False
        channels=["self_buff_native"]+(["self_buff_display"] if display_available else [])
        boss_event=result.get("lifecycle_preflight",{}).get("boss_event_channel") or {"enabled":False,"reason":"not_requested"}
        if boss_event.get("enabled"):channels.append("boss_buff_events")
        atomic_json(folder/"boss_buff_event_binding.json",boss_event)
        atomic_json(folder/"launch_config.json",config)
        pending_damage=[r['method'] for r in (result.get('joint_damage_context') or {}).get('receiver_binding',{}).get('routes',[]) if r.get('verification_state')=='pending_natural_callback']
        atomic_json(folder/"channel_status.json",{"display_channel_available":display_available,"display_channel_unavailable_reason":display_preflight.get("unavailable_reason"),"native_buff_channel_preserved":True,"boss_event_channel":boss_event,"damage_pending_methods":pending_damage,'settlement_channel':settlement_status})
        atomic_json(folder/"verified_scope.json",{"own_entity_id":scope["own_entity_id"],"scene_id":scope["scene_id"],"dungeon_sid":scope["dungeon_sid"],"space_no":scope["space_no"],"pve_verified":scope["pve_verified"],"training_verified":scope.get("training_verified",False),"channels":channels,"display_channel_available":display_available,"display_channel_unavailable_reason":display_preflight.get("unavailable_reason"),"boss_debuff_available":False,"boss_buff_event_channel":boss_event,"boss_debuff_observation_requested":mode=="pve","boss_debuff_channel":"sampled_interval_only" if mode=="pve" else None,"identity_mode":"fresh_runtime_entity_not_fixed_account","numeric_account_id_verified":False,"dungeon_catalog_verified":scope["pve_verified"],"damage_available":False,"damage_channel_requested":config.get("damage_probe_seconds") is not None or config.get("joint_manual_capture") is True,"damage_channel_kind":"bounded_candidates_not_verified_damage" if config.get("damage_probe_seconds") is not None or config.get("joint_manual_capture") is True else None})
        return result
    return inspect

def stop_requested(folder):
    if (folder/"stop.request").exists():return "operator_requested"
    try:return "ui_heartbeat_timeout" if time.time()-(folder/"ui.heartbeat").stat().st_mtime>15 else False
    except FileNotFoundError:return "ui_heartbeat_missing"

def run_session(folder,*,discover=discover_game,capture_module=None):
    folder=Path(folder).resolve();base=(capture_workspace(ROOT)/"logs_research/manual_captures").resolve()
    if folder.parent!=base:raise ValueError("session_outside_manual_capture_root")
    request=read_json(folder/"request.json")
    lock=read_json(base/"active_session.json")
    if not request or request.get("schema")!="yylogs.manual-capture/1" or request.get("session_id")!=folder.name or request.get("initiated_by_user") is not True or request.get("mode") not in ("pve","training") or request.get("maximum_seconds")!=600:raise ValueError("invalid_manual_capture_request")
    if not lock or lock.get("folder")!=str(folder):raise ValueError("capture_lock_mismatch")
    # Exclusive worker ownership prevents a second helper attaching to the same
    # session. The marker is never reused; every click creates a new directory.
    with (folder/"worker.claim").open("x",encoding="utf-8") as stream:stream.write(str(os.getpid()))
    identity=process_identity(os.getpid())
    if not identity:raise ValueError("worker_identity_unavailable")
    atomic_json(folder/"worker_identity.json",{**identity,"session_id":folder.name})
    if (folder/"capture_result.json").exists():raise FileExistsError("never_rerun_session")
    stop=lambda:stop_requested(folder)
    if stop():
        atomic_json(folder/"controller_status.json",{"state":"failed","error":"开始前已取消","cleanup_verified":True,"hook_mounted":False});return
    identity=discover()
    real_capture=capture_module is None
    if real_capture:
        import capture_pve_buff_lifecycle as capture_module
    config={**identity,"inspect_own_skill_metadata":True,"inspect_buff_dispatcher_metadata":True,"target_writes":False,"instrumentation_authorized":True,"duration_seconds":600,"manual_capture":True,"observe_display_status":True,"observe_self_state":True,"observe_boss_debuff":request["mode"]=="pve","purpose":"User-started self Buff plus verified Boss dispatcher observations and independent sampled Boss status; manual capture is not a combat boundary; no gameplay writes/calls, no automatic retry."}
    atomic_json(folder/"launch_config.json",config)
    probe=request.get("damage_probe_seconds")
    if probe is not None:
        if type(probe) is not int or not 1<=probe<=30 or request["mode"]!="pve":raise ValueError("invalid_joint_damage_probe")
        config.update(damage_probe_seconds=probe,duration_seconds=probe)
    manual_joint=request.get("joint_manual_capture",False)
    if type(manual_joint) is not bool:raise ValueError("joint_manual_capture_flag")
    if 'observe_settlement_panel' in request:
        if (request['observe_settlement_panel'] is not True or not manual_joint
                or type(request.get('settlement_postcombat_seconds')) is not int
                or not 1<=request['settlement_postcombat_seconds']<=90):
            raise ValueError('invalid_manual_settlement_request')
        config.update(observe_settlement_panel=True,
            settlement_postcombat_seconds=request['settlement_postcombat_seconds'])
    if manual_joint:
        if request["mode"]!="pve" or probe is not None:raise ValueError("invalid_manual_joint_request")
        from yylogs.manual_capture_timing import manual_joint_limits
        config.update(joint_manual_capture=True,damage_battle_seconds=request.get("damage_battle_seconds"),
            wait_for_pull_seconds=request.get("wait_for_pull_seconds"))
        manual_joint_limits(config)
    boundaries=[]
    inspector=make_inspector(capture_module,request["mode"],config,folder,boundaries if real_capture else None)
    def combined_stop():
        requested=stop()
        if requested:return requested
        return boundaries[0].stop_reason() if boundaries else False
    options={}
    if probe is not None or manual_joint:
        from joint_damage_channel import DamageCaptureChannel
        options["damage_channel_factory"]=lambda context:DamageCaptureChannel(folder,config,context["joint_damage_context"])
    if manual_joint:
        options["combat_started"]=lambda:bool(boundaries and boundaries[0].status.get("start"))
    if config.get('observe_settlement_panel') is True:
        from joint_settlement_channel import SettlementCaptureChannel
        options['settlement_channel_factory']=lambda context:(SettlementCaptureChannel(
            folder,config,context['joint_settlement_context']) if context.get('joint_settlement_context') else None)
        options['postcombat_stop_requested']=stop
        options['postcombat_begin']=lambda reason:[boundary.close(reason) for boundary in boundaries]
    result=None
    try:result=capture_module.run(config,folder,stop_requested=combined_stop,context_inspector=inspector,**options)
    finally:
        for boundary in boundaries:boundary.close((result or {}).get("host_stop_reason") or "capture_failed_without_verified_end")
    mounted=result.get("hook_mounted") is True or result.get("hook_start_attempted") is True
    clean=all(result.get(k) is True for k in ("script_unloaded","session_detached","cleanup_verified"))
    status="saved" if clean and result.get("status")=="manual_self_buff_capture_stopped" else ("cleanup_unverified" if mounted and not clean else "failed")
    summary={"state":status,"cleanup_verified":clean or not mounted,"hook_mounted":mounted,"result_status":result.get("status"),"error":result.get("error"),"folder":str(folder),"manual_window_not_combat":True,"host_stop_reason":result.get("host_stop_reason")}
    if boundaries:
        boundary=boundaries[0]
        summary["encounter_status"]=boundary.status
        summary.update({key:boundary.status.get(key) for key in ("own_entity_id","dungeon_sid","automatic_death_validated")})
        # An interruption after a verified start is a saved partial window, not
        # a failed preflight. Keep start-phase identity errors actionable while
        # avoiding a false "Boss not loaded" result for a completed window.
        summary["boundary_error"]=boundary.error if boundary.error else None
        summary["boundary_preflight_failure"]=(getattr(boundary,"failure",None)
                                               if boundary.error else None)
        # Preserve the actionable nested reason even when the outer capture
        # returned a generic preflight_failed_no_attach string.
        if boundary.error:
            summary["boundary_error_reason"]=boundary.error
            if summary.get("error") in (None,"preflight_failed_no_attach","preflight_failed_no_attach:boss_boundary_preflight_failed"):
                summary["error"]=boundary.error
    if (result.get("preflight_failure") or {}).get("damage_preflight_failure"):
        summary["damage_preflight_failure"]=result["preflight_failure"]["damage_preflight_failure"]
    if probe is not None or manual_joint:
        summary["bounded_joint_probe"]=probe is not None
        summary["joint_manual_capture"]=manual_joint
        summary["joint_capture_scope"]=read_json(folder/"joint_capture_scope.json")
        summary["damage_channel"]=result.get("damage_channel")
        summary['settlement_channel']=result.get('settlement_channel') or read_json(folder/'settlement_status.json')
        summary["full_encounter_damage_verified"]=False
    if clean:
        from yylogs.self_buff_timeline import write_report
        try:
            report=write_report(folder,folder/"self_buff_timeline.json")
            summary["buff_segments"]=report["counts"]["segments"]
            if result.get("damage_channel"):
                from export_pve_damage_entry_sample import export as export_damage
                try:summary["damage_export"]=export_damage(folder)
                except Exception as exc:summary["damage_export_error"]=str(exc)
            summary["observation_window_available"]=bool(report.get("encounter_windows"))
            summary["partial_observation"]=report.get("partial_observation",False)
            summary["combat_window_verified"]=bool(report.get("encounter_start_verified") and report.get("encounter_end_verified"))
            boss=report.get("boss_debuff") or {}
            summary["boss_debuff_gap_count"]=len(boss.get("gaps",[]))
            summary["boss_debuff_outside_capture_rows"]=boss.get("outside_capture_rows",0)
            debuff_status=read_json(folder/"boss_debuff_status.json") or {}
            summary["boss_debuff_observation_failed"]=debuff_status.get("observation_failed",False)
            summary["manual_window_not_combat"]=not summary["combat_window_verified"]
            atomic_json(base/("latest_joint_probe.json" if probe is not None else "latest_saved.json"),{"folder":str(folder),"session_id":folder.name})
        except Exception as exc:summary["timeline_error"]=str(exc)
    atomic_json(folder/"controller_status.json",summary)

def main():
    parser=argparse.ArgumentParser();parser.add_argument("--session",type=Path,required=True);args=parser.parse_args()
    folder=args.session.resolve()
    if folder.parent!=(capture_workspace(ROOT)/"logs_research/manual_captures").resolve():raise ValueError("invalid_worker_path")
    with (folder/"worker_output.txt").open("x",encoding="utf-8") as stream,contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
        try:run_session(folder)
        except Exception as exc:
            traceback.print_exc()
            result=read_json(folder/"capture_result.json") or {}
            # Unhandled failures after an attempted attach cannot claim cleanup.
            began=(folder/"preflight.json").exists()
            clean=(result.get("cleanup_verified") is True) or not began
            atomic_json(folder/"controller_status.json",{"state":"failed" if clean else "cleanup_unverified","error":str(exc),"cleanup_verified":clean,"hook_mounted":result.get("hook_mounted"),"automatic_retry":False})
            return 2
    return 0
if __name__=="__main__":raise SystemExit(main())
