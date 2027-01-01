"""Sample only the locked PVE NPC's named buff state and existing PVE totals.
No event hooks, game calls or writes. Observed intervals are NOT exact buff events or rDPS.
"""
from pathlib import Path
import sys, json, argparse, time, hashlib, os
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_readonly_pve_attribution as a
import inspect_readonly_server_pve as server
import watch_readonly_pve_cache as w
from probe_readonly_without_debug import execute_once
c=a.c
ALLOWED_DUNGEON_SID=25
WAIT_SECONDS=300
ACTIVE_SECONDS=120
TOTAL_SECONDS=420
TOTAL_CALLS=65000
TOTAL_BYTES=16*1024*1024

class Session(c.PveSession):
    def __init__(self,api,handle,report,total):
        super().__init__(api,handle,report);self.total=total
    def read(self,address,size):
        if self.total['read_calls_attempted']+self.report['read_calls_attempted']>=TOTAL_CALLS or self.total['requested_bytes']+self.report['requested_bytes']+size>TOTAL_BYTES:
            raise c.ProbeFailure('attribution_total_budget')
        return super().read(address,size)

def scalar_field(s,obj,key,seed):
    return w.scalar(s,a.optional(s,obj,key,seed))

def class_names(s,obj):
    if obj.get('tag')!=0x4c:return []
    head=s.read(int(obj['pointer'],16),32)
    if head[8]!=12:raise c.ProbeFailure('target_instance_gc')
    klass=int.from_bytes(head[16:24],'little');seen=set();names=[]
    for _ in range(12):
        if klass in seen:raise c.ProbeFailure('target_class_cycle')
        seen.add(klass);b=s.read(klass,56)
        if b[8]!=11:raise c.ProbeFailure('target_class_gc')
        name=c.lua.value(b[24:40]);base=c.lua.value(b[40:56])
        names.append(w.scalar(s,name))
        if base['type']=='nil':return names
        if base.get('tag')!=0x4b:raise c.ProbeFailure('target_base_class_type')
        klass=int(base['pointer'],16)
    raise c.ProbeFailure('target_class_depth')

def sample(s,ctx,descriptor_cache=None):
    if descriptor_cache is None:descriptor_cache={}
    seed=ctx['seed'];space=a.optional(s,ctx['game_globals'],'space',seed)
    sid=scalar_field(s,space,'dungeon_sid',seed)
    out={'timestamp':w.now(),'scope':'sampled PVE current locked NPC only','dungeon_sid':sid,
         'rdps_supported':False,'exact_buff_events':False}
    if sid!=ALLOWED_DUNGEON_SID:
        out['status']='waiting_for_allowlisted_pve';return out
    out['space_id']=scalar_field(s,space,'_space_id',seed)
    # PVE totals must survive target loss/death; buffs still require a locked NPC.
    types=w.load_stat_types(s,ctx['globals'],seed)
    out['pve_cumulative_cache']=w.capture(s,ctx,types)
    out['cumulative_cache_current_fight_link_verified']=False
    # Totals-only records also require the same PVE scene after reading.
    if a.optional(s,ctx['game_globals'],'space',seed)!=space or scalar_field(s,space,'dungeon_sid',seed)!=ALLOWED_DUNGEON_SID:
        raise c.ProbeFailure('pve_space_changed_during_cache')
    locked=a.optional(s,ctx['player'],'_locked_target_id',seed)
    if locked['type']!='string':out['status']='pve_waiting_for_locked_npc';return out
    eid=w.scalar(s,locked)
    if eid==a.EXPECTED_ENTITY:raise c.ProbeFailure('self_target_not_boss')
    entities=a.optional(s,space,'_entities',seed);target=a.optional(s,entities,eid,seed)
    if not a.exists(target):out.update(status='pve_locked_entity_not_loaded',target_id=eid);return out
    names=class_names(s,target)
    if 'Npc' not in names:
        out.update(status='pve_locked_entity_not_npc',target_class_names=names);return out
    if scalar_field(s,target,'id',seed)!=eid:raise c.ProbeFailure('locked_npc_identity')
    out.update(status='pve_locked_npc_sample',target_id=eid,target_class_names=names,buffs=[])
    bag=a.optional(s,target,'_buffs',seed)
    for key,buff in a.buff_objects(s,bag):
        record={'buff_key':key}
        for field in ('id','buff_no','owner_id','fromer_id'):record[field]=scalar_field(s,buff,field,seed)
        if record['owner_id']!=eid:raise c.ProbeFailure('buff_owner_target_mismatch')
        sysdata=a.optional(s,buff,'_sys_data',seed)
        cache_key=(out['space_id'],record['buff_no'],sysdata.get('pointer'))
        if cache_key not in descriptor_cache:
            if len(descriptor_cache)>=128:raise c.ProbeFailure('descriptor_cache_limit')
            descriptor={}
            for field in ('buff_name','buff_detail','buff_icon','buff_estimate','buff_attribute_type','buff_attribute_value'):
                v=a.optional(s,sysdata,field,seed)
                if a.exists(v):descriptor[field]=server.PveSnapshot(s).read(v)
            descriptor_cache[cache_key]=descriptor
        record['sys_data']=descriptor_cache[cache_key]
        record['descriptor_cached_not_dynamic_state']=True
        record['source_is_local_runtime_entity']=record['fromer_id']==a.EXPECTED_ENTITY
        out['buffs'].append(record)
    out['sampled_interval_only']=True
    out['timed_damage_events_captured']=False
    out['raw_buff_start_end_decoded']=False
    # No use-after-scene-transition acceptance; any identity change stops without retry.
    if a.optional(s,ctx['game_globals'],'space',seed)!=space or a.optional(s,ctx['player'],'_locked_target_id',seed)!=locked:
        raise c.ProbeFailure('target_or_space_changed_during_sample')
    if a.optional(s,space,'dungeon_sid',seed).get('value')!=ALLOWED_DUNGEON_SID:raise c.ProbeFailure('pve_gate_changed_during_sample')
    if a.optional(s,entities,eid,seed)!=target:raise c.ProbeFailure('target_instance_changed_during_sample')
    return out

def collect(pid,root,pe,outdir,seconds=TOTAL_SECONDS,api=None,clock=time.monotonic,sleep=time.sleep):
    r={'timestamp':w.now(),'pid':pid,'collector_pid':os.getpid(),'status':'preflight','read_calls_attempted':0,
       'requested_bytes':0,'bytes_transferred':0,'handle_closed':None,'target_writes':False,'injection_or_hook':False,
       'game_function_calls':False,'heap_scan':False,'automatic_retry':False,'rdps_supported':False,
       'user_reported_account_id':'0356083817','numeric_account_id_verified':False,'allowed_dungeon_sid':ALLOWED_DUNGEON_SID,
       'poll_interval_seconds':2,'maximum_read_calls':TOTAL_CALLS,'maximum_read_bytes':TOTAL_BYTES,'maximum_seconds':seconds,'polls':0,'saved_npc_samples':0}
    handle=None
    def status(state):
        v={k:r[k] for k in ('pid','collector_pid','polls','saved_npc_samples','read_calls_attempted','bytes_transferred','rdps_supported')}
        v.update(timestamp=w.now(),status=state,handle_closed=r['handle_closed'])
        p=outdir/'watch_status.json';temp=outdir/'watch_status.tmp';temp.write_text(json.dumps(v,indent=2),encoding='utf-8');temp.replace(p)
    try:
        api=api or c.common.ExactWindowsReadOnly();handle=c.playerloc.attach(pid,root,pe,api,r)
        image=api.image_path(handle)
        if c.common.ntpath.normcase(c.common.ntpath.normpath(image))!=c.common.ntpath.normcase(c.common.ntpath.normpath(str(pe.path))):raise c.ProbeFailure('path_identity')
        base=api.main_module(handle,image);start=clock();first_pve=None;seen_pve=False;descriptor_cache={}
        with (outdir/'npc_buff_samples.jsonl').open('x',encoding='utf-8') as f:
            while clock()-start<seconds:
                pr={'read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0};s=Session(api,handle,pr,r)
                try:
                    ctx=w.inspect_current(s,base,pe,a.EXPECTED_ENTITY)
                    record=sample(s,ctx,descriptor_cache);r['polls']+=1
                    if record['dungeon_sid']==ALLOWED_DUNGEON_SID:
                        seen_pve=True
                        if first_pve is None:first_pve=clock()
                        f.write(json.dumps(record,ensure_ascii=False,allow_nan=False)+'\n');f.flush();os.fsync(f.fileno())
                        if record['status']=='pve_locked_npc_sample':r['saved_npc_samples']+=1
                    elif seen_pve:
                        r['status']='pve_space_left_saved_samples';break
                    if first_pve is None and clock()-start>=WAIT_SECONDS:r['status']='waiting_expired_no_pve';break
                    if first_pve is not None and clock()-first_pve>=ACTIVE_SECONDS:r['status']='active_window_complete';break
                finally:
                    for k in ('read_calls_attempted','requested_bytes','bytes_transferred'):r[k]+=pr[k]
                status(record['status']);sleep(2)
            else:r['status']='finite_watch_complete'
        if r['status']=='preflight':r['status']='finite_watch_complete'
    except c.ProbeFailure as e:r.update(status='stopped_on_failure',failed_operation=e.operation,win32_error=e.code,error_detail=e.detail)
    except Exception as e:r.update(status='unexpected_error_no_retry',error_type=type(e).__name__,error_detail=str(e))
    finally:
        if handle is not None:
            try:api.close(handle);r['handle_closed']=True
            except Exception as e:r.update(status='stopped_on_failure',handle_close_error=str(e))
        status(r['status'])
    return r

def main():
    p=argparse.ArgumentParser();p.add_argument('--pid',type=int,required=True);p.add_argument('--game-root',required=True);p.add_argument('--out',type=Path,required=True);args=p.parse_args()
    with args.out.open('x',encoding='utf-8') as f:
        pe=c.common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe')
        report=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:collect(pid,root,pe,args.out.parent))
        report['scope']='Finite PVE allowlist gate; locked NPC named buff observations and PVE cumulative cache only. No hooks, target calls/writes or heap scan.'
        json.dump(report,f,ensure_ascii=False,indent=2)
    print(json.dumps({'status':report['status']}));return 2 if report['status'] in ('stopped_on_failure','unexpected_error_no_retry') else 0
if __name__=='__main__':raise SystemExit(main())
