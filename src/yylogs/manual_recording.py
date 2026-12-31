"""Read saved archive state and write settings. This edition starts no collection worker."""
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
    # Legacy worker records are never active in the private archive.
    return None
def published_worker_alive(folder):
    return False
