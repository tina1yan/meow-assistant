"""Finite exact-path PVE attribution preflight. No hooks, writes, target calls or heap scan."""
from pathlib import Path
import sys, json, argparse, hashlib
sys.path.insert(0, str(Path(__file__).resolve().parent))
import inspect_readonly_server_pve as server
import inspect_readonly_pve_cache as c
import watch_readonly_pve_cache as w
from probe_readonly_without_debug import execute_once

EXPECTED_ENTITY = 'Z9Xg31HEorF1MrYP'
BUFF_KEYS = ('id', 'buff_no', 'owner_id', 'fromer_id', '_server_buff')
PAYLOAD_KEYS = ('ID', 'No', 'level', 'duration', 'start_ts', 'charge_level', 'fromid', 'skill_id')

def exists(v):
    return v['type'] not in ('nil', 'missing')

def optional(s, obj, key, seed):
    if not exists(obj):return {'type':'missing'}
    if obj.get('tag')==0x5a:return s.map_lookup(int(obj['pointer'],16),key,seed,gc_tag=26)
    return server.named(s,obj,key,seed)

def field(s, obj, key, seed, snapshot=False):
    v = optional(s, obj, key, seed)
    return {'value_type':v, 'snapshot':server.PveSnapshot(s).read(v) if snapshot and exists(v) else w.scalar(s,v)}

def buff_objects(s, bag, *, max_items=64, max_log_nodes=7):
    """Only the named current entity's buff map; never recursively walk object references."""
    if type(max_items) is not int or not 1 <= max_items <= 256 or type(max_log_nodes) is not int or not 0 <= max_log_nodes <= 9:
        raise ValueError("invalid_buff_collection_limits")
    if not exists(bag): return []
    if bag['type'] == 'table':
        address=int(bag['pointer'],16); h=s.table(address)
        if h['alimit'] or h['lognodes'] > max_log_nodes: raise c.ProbeFailure('bounded_buff_map_limit')
        count=1<<h['lognodes'];ptr=h['nodes'];header=s.read(address,64)
        def unchanged(): return s.read(address,64)==header
    elif bag.get('tag') == 0x4a:
        address=int(bag['pointer'],16);header=s.read(address,40)
        if header[8]!=10 or header[20]>max_log_nodes:raise c.ProbeFailure('bounded_buff_dict_limit')
        count=1<<header[20];ptr=int.from_bytes(header[24:32],'little')
        def unchanged(): return s.read(address,40)==header
    else: raise c.ProbeFailure('unsupported_buff_map')
    data=s.read(ptr,count*24);out=[]
    for i in range(count):
        node=data[i*24:(i+1)*24];v=c.lua.value(node)
        if v['type']=='nil':continue
        if len(out)>=max_items:raise c.ProbeFailure('bounded_buff_count',detail=str(max_items))
        if node[9] in (0x44,0x54):key=s.string(int.from_bytes(node[16:24],'little'))
        elif node[9]==3:key=int.from_bytes(node[16:24],'little',signed=True)
        else:raise c.ProbeFailure('unsupported_buff_key')
        if v.get('tag') not in (0x4c,0x4a) and v['type']!='table':raise c.ProbeFailure('unsupported_buff_object')
        out.append((key,v))
    if not unchanged():raise c.ProbeFailure('buff_map_changed_during_read')
    return out

def read_buffs(s, player, seed):
    bag=optional(s,player,'_buffs',seed);out={'map_type':bag,'records':[]}
    for key,obj in buff_objects(s,bag):
        record={'map_key':key,'fields':{k:field(s,obj,k,seed) for k in BUFF_KEYS if k!='_server_buff'}}
        payload=optional(s,obj,'_server_buff',seed);record['server_payload_type']=payload
        if exists(payload):record['payload']={k:field(s,payload,k,seed) for k in PAYLOAD_KEYS}
        # Static _sys_data is read only at exact selected field names, no datam enumeration.
        sysdata=optional(s,obj,'_sys_data',seed);record['sys_data_type']=sysdata
        if exists(sysdata):record['sys_data']={k:field(s,sysdata,k,seed) for k in ('buff_name','buff_desc','buff_icon','buff_estimate','buff_tag')}
        out['records'].append(record)
    return out

def inspect_context(s,ctx):
    seed=ctx['seed'];local=ctx['player'];G=ctx['game_globals'];remote=ctx['server_player']
    out={'local_entity_id':EXPECTED_ENTITY,'player_buffs':read_buffs(s,local,seed)}
    out['locked_target']=field(s,local,'_locked_target_id',seed)
    space=optional(s,G,'space',seed);out['local_space_type']=space
    data=optional(s,space,'_local_space_data',seed);out['space_data_type']=data
    out['dungeon_combat_stat_detail']=field(s,data,'dungeon_combat_stat_detail',seed,snapshot=True)
    out['space_time_cost']=field(s,data,'time_cost',seed)
    # Exact fields named by current static PVE damage-statistics module only.
    out['server_player_stat_fields']={k:field(s,remote,k,seed,snapshot=True) for k in ('combat_stat','combat_stat_detail','own_skill_counter','own_skill_detail')}
    out['server_space_type']=optional(s,remote,'_space',seed)
    return out

def collect(pid,root,pe,api=None):
    r=dict(pid=pid,timestamp=w.now(),status='preflight',read_calls_attempted=0,requested_bytes=0,bytes_transferred=0,
           handle_closed=None,target_writes=False,injection_or_hook=False,game_function_calls=False,heap_scan=False,
           automatic_retry=False,rdps_supported=False,user_reported_account_id='0356083817',numeric_account_id_verified=False)
    handle=None
    try:
        evidence=Path(__file__).resolve().parents[1]/'logs_research/readonly_dict_native_api_20261024/probe_result.json'
        if hashlib.sha256(evidence.read_bytes()).hexdigest()!='b126d4964b19b755fd6c2793bf584bf93fc6fce5cd966fc08c21d5bde62d2aa6':raise c.ProbeFailure('dict_evidence_identity')
        api=api or c.common.ExactWindowsReadOnly();handle=c.playerloc.attach(pid,root,pe,api,r)
        image=api.image_path(handle)
        if c.common.ntpath.normcase(c.common.ntpath.normpath(image))!=c.common.ntpath.normcase(c.common.ntpath.normpath(str(pe.path))):raise c.ProbeFailure('path_identity')
        base=api.main_module(handle,image);s=c.PveSession(api,handle,r)
        ctx=w.inspect_current(s,base,pe,EXPECTED_ENTITY)
        r['context']=inspect_context(s,ctx)
        r['status']='pve_attribution_paths_inspected'
    except c.ProbeFailure as e:r.update(status='stopped_on_failure',failed_operation=e.operation,win32_error=e.code,error_detail=e.detail)
    except Exception as e:r.update(status='unexpected_error_no_retry',error_type=type(e).__name__,error_detail=str(e))
    finally:
        if handle is not None:
            try:api.close(handle);r['handle_closed']=True
            except Exception as e:r.update(status='stopped_on_failure',handle_close_error=str(e))
    return r

def main():
    p=argparse.ArgumentParser();p.add_argument('--pid',type=int,required=True);p.add_argument('--game-root',required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    with a.out.open('x',encoding='utf-8') as f:
        pe=c.common.PE(Path(a.game_root)/'Engine/Binaries/Win64r/yysls.exe')
        result=execute_once(a.pid,a.game_root,probe_fn=lambda pid,root:collect(pid,root,pe))
        json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps({'status':result['status']}));return 0 if result['status']=='pve_attribution_paths_inspected' else 2
if __name__=='__main__':raise SystemExit(main())
