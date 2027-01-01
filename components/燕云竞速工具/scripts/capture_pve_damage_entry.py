"""Finite opt-in PVE decode-boundary instrumentation; not a full logger.
Game entry routing is modified by Frida Interceptor; gameplay fields are not.
No anti-cheat bypass, privilege enabling, scanning or retries.
"""
from pathlib import Path
import argparse,datetime,hashlib,json,sys,threading,time,os
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'scripts'),str(ROOT)]
from yylogs.runtime_scope import is_supported_pve_sid
from yylogs.actor_names import valid_name
import probe_readonly_native_receive_metadata as native
import verify_pve_upstream_sync_retention as upstream
import pve_client_sync_snapshots as snapshots
import pve_unlocked_candidates as candidates
import watch_readonly_pve_target_buffs as actor_classes
import pve_damage_receiver_identity as receiver_identity
import pve_damage_capture_scope as capture_scope
from pve_damage_capture_timing import TrainingFirstHitWindow,validate_tail_config,TrainingSustainedWindow,validate_sustained_config,TrainingManualWindow,validate_manual_config,manual_stop_requested
own=native.own
ENTRY_RVA=0x4e9cc50
ENTRY_SHA='80be1cddd2fb08d7d4e79cd3fdc1efed262c4688db1346b2e8d94f05b7825623'
WORKER_SHA='d0b24ebfff3f0ef2624b4d4b637e13c72daea1447bf8179312a0d0111f960167'
AGENT=ROOT/'scripts/pve_damage_entry_probe.js'

def inspect(s,ctx,pe,require_pve,bind_receiver=False,training_scope=None):
    s.report['damage_preflight_stage']='decode_entry_identity'
    if not upstream.verify()['passed']:raise own.c.ProbeFailure('upstream_static_proof')
    base=s.api.main_module(s.handle,str(pe.path));v={'type':'table','pointer':hex(ctx['globals'])}
    for key in ('package','loaded','cmsgpack','unpack'):v=own.a.optional(s,v,key,ctx['seed'])
    ident=native.native_identity(s,v,base,pe.image_size)
    if ident.get('rva')!=hex(ENTRY_RVA):raise own.c.ProbeFailure('unpack_binding_changed')
    raw=s.read(base+ENTRY_RVA,512);worker=s.read(base+0x4e9cab0,512)
    if hashlib.sha256(raw).hexdigest()!=ENTRY_SHA or hashlib.sha256(worker).hexdigest()!=WORKER_SHA:raise own.c.ProbeFailure('unpack_code_changed')
    result=dict(status='decode_entry_verified_not_captured',seed=ctx['seed'],G=ctx['game_globals']['pointer'],
        global_state=s.report['root']['global_state'],own_entity_id=ctx['entity_id'],rva=ENTRY_RVA,
        expected_prefix=raw[:16].hex(),dungeon_sid=None,scene_id=None,
        max_decode_calls=10000,max_records=2000,agent_deadline_ms=15000)
    space=own.a.optional(s,ctx['game_globals'],'space',ctx['seed'])
    sid=own.w.scalar(s,own.a.optional(s,space,'dungeon_sid',ctx['seed']))
    result['observed_dungeon_sid']=sid
    result['in_verified_pve']=is_supported_pve_sid(sid)
    if require_pve or training_scope is not None:
        space,result['dungeon_sid'],result['scene_id']=capture_scope.scene(s,ctx,training_scope)
        if training_scope is not None:
            result['training_scope']=training_scope
            result['in_allowlisted_training_scene']=True
            result['training_dummy_identity_verified']=False
        s.report['damage_preflight_stage']='scene_actor_metadata'
        roster=[]
        for entity,obj in candidates.registry_entries(s,own.a.optional(s,space,'_entities',ctx['seed'])):
            names=actor_classes.class_names(s,obj)
            row=dict(entity_id=entity,class_names=names,is_own=entity==ctx['entity_id'],party_membership_verified=False)
            if any(name in names for name in ('PlayerAvatar','Avatar','AIAvatar','Npc')):
                row['character_name'],row['character_name_source']=read_character_name(s,obj,ctx['seed'],names)
            roster.append(row)
        capture_scope.scene(s,ctx,training_scope)
        result['scene_actor_metadata']=roster
    if bind_receiver:
        if s.report.get('defer_damage_receiver_body') is True:
            result['receiver_binding']=receiver_identity.inspect(s,ctx,base,defer_unmaterialized=True)
        else:result['receiver_binding']=receiver_identity.inspect(s,ctx,base)
    return result

def read_character_name(s,obj,seed,class_names=()):
    """Read bounded, named avatar/NPC fields; never call an in-game getter."""
    avatar=any(name in class_names for name in ('PlayerAvatar','Avatar','AIAvatar'))
    npc='Npc' in class_names
    paths=[]
    if avatar:paths.extend((('_avatar_data','nickname'),('data','nickname'),('base','nickname'),('nickname',)))
    if npc:paths.extend((('_npc_name',),('data_from_sunshine','name'),('logic_data','name'),('base','nickname'),('name',)))
    for path in paths:
        current=obj
        try:
            for key in path:
                current=own.a.optional(s,current,key,seed)
                if not own.a.exists(current):break
            if not own.a.exists(current):continue
            value=own.w.scalar(s,current)
        except own.c.ProbeFailure:
            continue
        if valid_name(value):
            return value.strip(),'.'.join(path)
    return None,'unavailable'

def run(config,folder):
    if config.get('instrumentation_authorized') is not True:raise ValueError('explicit_instrumentation_authorization_required')
    duration=config.get('duration_seconds',3);armed=config.get('capture_damage',False)
    if type(duration) is not int or not 1<=duration<=30 or type(armed) is not bool:raise ValueError('finite_duration_or_mode')
    report=dict(status='preflight',started_at=datetime.datetime.now().astimezone().isoformat(),
        mode='capture' if armed else 'attach_smoke_disarmed',target_entry_routing_modified=False,target_process_instrumentation_loaded=False,
        gameplay_fields_modified=False,anti_cheat_or_protection_modified=False,collector_privilege_enable_requested=False,frida_internal_privilege_behavior_audited=False,
        automatic_retry=False,full_logging_verified=False,team_damage_verified=False,damage_candidates=0,
        session_detached=None,script_unloaded=None,background_collection_active=False)
    bind_receiver=config.get('bind_receiver_identity',False)
    if type(bind_receiver) is not bool:raise ValueError('receiver_binding_flag')
    training_scope=config.get('training_scope')
    if training_scope is not None:
        capture_scope.validate_training_scope(training_scope)
        if not bind_receiver:raise ValueError('training_requires_verified_receiver_binding')
    tail=validate_tail_config(config,armed,training_scope,bind_receiver)
    sustained=validate_sustained_config(config,armed,training_scope,bind_receiver)
    manual=validate_manual_config(config,armed,training_scope,bind_receiver)
    window=TrainingManualWindow(manual) if manual else (TrainingSustainedWindow(duration,sustained) if sustained else (TrainingFirstHitWindow(duration,tail) if tail else None))
    report['training_first_hit_timing_requested']=bool(tail or sustained)
    report['training_manual_stop_requested']=bool(manual)
    report['training_sustained_record_requested']=bool(sustained)
    report['receiver_binding_requested']=bind_receiver
    report['training_probe_requested']=training_scope is not None
    folder=Path(folder);preflight=None;session=None;script=None;stop=threading.Event();journal=None
    try:
        for item in config['pinned_files']:
            if hashlib.sha256(Path(item['path']).read_bytes()).hexdigest().lower()!=item['sha256'].lower():raise ValueError('pinned_file_changed: '+item['path'])
        pe=own.c.common.PE(Path(config['game_root'])/'Engine/Binaries/Win64r/yysls.exe');plan=own.identity.load_plan()
        original=own.Session;own.Session=native.GuardedSession
        try:preflight=native.execute_once(config['game_pid'],config['game_root'],probe_fn=lambda pid,root:own.collect(pid,root,pe,config,plan,api=native.CodeAPI(),inspector=lambda s,c:inspect(s,c,pe,armed,bind_receiver,training_scope)))
        finally:own.Session=original
        (folder/'preflight.json').write_text(json.dumps(preflight,ensure_ascii=False,indent=2),encoding='utf-8')
        if preflight['status']!=own.SUCCESS:raise ValueError('preflight_stopped_no_attach')
        agent_config=preflight['game_probe']['context'];agent_config['agent_deadline_ms']=(manual+10 if manual else duration+tail+sustained+5)*1000
        exported_config={k:v for k,v in agent_config.items() if k not in ('G','global_state','seed')}
        (folder/'verified_scope.json').write_text(json.dumps(exported_config,ensure_ascii=False,indent=2),encoding='utf-8')
        if config.get('preflight_only') is True:
            report.update(status='preflight_complete_no_attachment',observed_dungeon_sid=agent_config['observed_dungeon_sid'],
                in_verified_pve=agent_config['in_verified_pve'],hook_mounted=False)
            return report
        source=AGENT.read_text(encoding='utf-8').replace('__CONFIG__',json.dumps(agent_config))
        if bind_receiver:
            if not agent_config.get('receiver_binding'):raise ValueError('receiver_binding_missing')
            source+='\n'+(ROOT/'scripts/pve_damage_receiver_context.js').read_text(encoding='utf-8')
        sys.path.insert(0,str(ROOT/'.tools/capture_dependencies'));import frida
        report['frida_version']=frida.__version__
        journal=(folder/'entry_events.jsonl').open('x',encoding='utf-8',buffering=1)
        def message(msg,data):
            row=dict(received_at=datetime.datetime.now().astimezone().isoformat(),message=msg)
            if data:report['unexpected_binary_payload']=True;stop.set();return
            journal.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n');journal.flush()
            if msg.get('type')=='error':report['agent_error']=msg;stop.set()
            payload=msg.get('payload',{})
            if payload.get('kind')=='armed' and window is not None:
                window.arm(time.monotonic());report['capture_timing']=window.snapshot()
            if payload.get('kind')=='damage_candidate':
                report['damage_candidates']+=1
                if window is not None:
                    window.observe_candidate(time.monotonic());report['capture_timing']=window.snapshot()
            if payload.get('kind')=='stopped':report['agent_stop']=payload;stop.set()
        session=frida.get_local_device().attach(config['game_pid']);report['session_detached']=False
        session.on('detached',lambda *args:stop.set());script=session.create_script(source,name='yylogs-single-decode-diagnostic');script.on('message',message)
        script.load();report['script_unloaded']=False;report['target_process_instrumentation_loaded']=True
        script.exports_sync.start();report['hook_mounted']=True;report['target_entry_routing_modified']=True
        if armed:script.exports_sync.arm()
        report['status']='damage_sample_window' if armed else 'attached_disarmed_no_damage_capture'
        (folder/'attach_ready.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        if window is None:
            stop.wait(duration)
        else:
            # Require the agent's actual armed acknowledgement before timed testing.
            # Manual mode waits for local operator stop; all modes have a fixed safety cap.
            if window.armed_at is None:raise ValueError('training_arm_ack_missing')
            while not stop.is_set():
                if manual and manual_stop_requested(folder):
                    report['operator_stop_received']=True
                    report['host_stop_reason']='operator_requested'
                    break
                remaining=window.remaining(time.monotonic())
                if remaining<=0:
                    report['host_stop_reason']='manual_window_safety_cap' if manual else 'fixed_window_elapsed'
                    break
                stop.wait(min(remaining,0.05))
            report['capture_timing']=window.snapshot()
        try:script.exports_sync.stop()
        except Exception as exc:report['stop_rpc_error']=str(exc)
        report['status']='agent_error_stopped_no_retry' if report.get('agent_error') or report.get('agent_stop',{}).get('errors',0) else 'window_ended_no_completeness_claim'
    except Exception as exc:report.update(status='stopped_no_retry',error_type=type(exc).__name__,error=str(exc))
    finally:
        if script is not None:
            try:script.unload();report['script_unloaded']=True
            except Exception as exc:report['unload_error']=str(exc)
        if session is not None:
            try:session.detach();report['session_detached']=True
            except Exception as exc:report['detach_error']=str(exc)
        if journal is not None:journal.flush();os.fsync(journal.fileno());journal.close()
        report['finished_at']=datetime.datetime.now().astimezone().isoformat()
        (folder/'capture_result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--config',required=True,type=Path);args=ap.parse_args()
    config=json.loads(args.config.read_text(encoding='utf-8-sig'));folder=args.config.parent
    if (folder/'capture_result.json').exists():raise FileExistsError('Never rerun a completed window')
    result=run(config,folder);print(json.dumps(result,ensure_ascii=False));return 0 if result['status'] in ('window_ended_no_completeness_claim','preflight_complete_no_attachment') else 2
if __name__=='__main__':raise SystemExit(main())
