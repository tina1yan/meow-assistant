"""Read only the evidenced server PlayerAvatar singleton and its PVE cache."""
from pathlib import Path
import sys,json,argparse,datetime,hashlib
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_readonly_pve_cache as c
import watch_readonly_pve_cache as w
from probe_readonly_without_debug import execute_once
SUCCESS='server_pve_cache_inspected'

def named(s,v,key,seed):
    if v.get('tag')==0x4a:return s.map_lookup(int(v['pointer'],16),key,seed,gc_tag=10)
    if v['type']=='table':return s.lookup(int(v['pointer'],16),key,seed)
    if v.get('tag')==0x4c:return s.instance_lookup(int(v['pointer'],16),key,seed)
    if v.get('tag')==0x4b:
        b=s.read(int(v['pointer'],16),72)
        if b[8]!=11 or b[64]!=0x5a:raise c.ProbeFailure('server_class_layout')
        return s.map_lookup(int.from_bytes(b[56:64],'little'),key,seed)
    raise c.ProbeFailure('unsupported_server_value',detail=json.dumps(v))


class PveSnapshot(w.Snapshot):
    def read(self,v,depth=0):
        tag=v.get('tag')
        if tag not in (0x4a,0x49):return super().read(v,depth)
        if depth>w.MAX_DEPTH:raise c.ProbeFailure('pve_snapshot_depth')
        address=int(v['pointer'],16)
        if address in self.active:raise c.ProbeFailure('pve_snapshot_cycle')
        self.tables+=1
        if self.tables>w.MAX_TABLES:raise c.ProbeFailure('pve_snapshot_tables')
        self.active.add(address)
        b=self.s.read(address,40)
        if b[8]!=(tag&0x3f):raise c.ProbeFailure('pve_container_gc_tag')
        if tag==0x49:
            count=int.from_bytes(b[16:20],'little')
            if count>w.MAX_ARRAY:raise c.ProbeFailure('pve_list_count')
            ptr=int.from_bytes(b[24:32],'little');data=self.s.read(ptr,count*16) if count else b''
            result={'kind':'list','items':[]}
            for i in range(count):
                self.bump();result['items'].append(self.read(c.lua.value(data[i*16:i*16+16]),depth+1))
        else:
            if b[20]>11:raise c.ProbeFailure('pve_dict_node_bound')
            count=1<<b[20];ptr=int.from_bytes(b[24:32],'little');data=self.s.read(ptr,count*24)
            result={'kind':'dict','entries':[]}
            for i in range(count):
                n=data[i*24:i*24+24];vv=c.lua.value(n)
                if vv['type']=='nil':continue
                if n[9] not in (0x44,0x54,3,19,1,17):raise c.ProbeFailure('pve_dict_key_type')
                key=w.scalar(self.s,c.lua.value(n[16:24]+bytes([n[9]])+bytes(7)))
                self.bump();result['entries'].append({'key':key,'value':self.read(vv,depth+1)})
        if self.s.read(address,40)!=b:raise c.ProbeFailure('pve_container_changed')
        self.active.remove(address)
        return result

def read_ui_settlement(s,G,seed):
    result={}
    manager=named(s,G,'ui_manager',seed);result['ui_manager']=manager
    windows=named(s,manager,'all_windows',seed);result['all_windows']=windows
    window=named(s,windows,'TeamStatisticWindow',seed);result['team_window_collection']=window
    if window['type']=='table':
        tab=s.table(int(window['pointer'],16))
        if tab['alimit']!=1:raise c.ProbeFailure('settlement_window_count')
        window=c.lua.value(s.read(tab['array'],16))
    elif window.get('tag')==0x49:
        lb=s.read(int(window['pointer'],16),32)
        if lb[8]!=9:raise c.ProbeFailure('window_list_tag')
        if int.from_bytes(lb[16:20],'little')!=1:raise c.ProbeFailure('settlement_window_count')
        window=c.lua.value(s.read(int.from_bytes(lb[24:32],'little'),16))
    result['team_window']=window
    if window['type'] not in ('missing','nil'):
        controller=named(s,window,'controller',seed);result['team_controller']=controller
        if controller['type'] not in ('missing','nil'):
            result['ui_settlement_fields']={}
            for key in ('_members_info','_stat_data','_statistic_data'):
                val=named(s,controller,key,seed)
                result['ui_settlement_fields'][key]={'value_type':val,'snapshot':PveSnapshot(s).read(val)}
            kwargs=named(s,controller,'_init_kwargs',seed)
            result['ui_settlement_kwargs']={}
            if kwargs['type'] not in ('nil','missing'):
                for key in ('stat_data','members_info','time_cost'):
                    val=named(s,kwargs,key,seed)
                    result['ui_settlement_kwargs'][key]={'value_type':val,'snapshot':PveSnapshot(s).read(val)}
            result['ui_settlement_data_collected']=any(x['value_type']['type'] not in ('nil','missing') for x in result['ui_settlement_fields'].values())
    return result

def collect(pid,root,pe,api=None):
    r=dict(pid=pid,timestamp=w.now(),status='preflight',read_calls_attempted=0,requested_bytes=0,bytes_transferred=0,handle_closed=None,target_writes=False,injection_or_hook=False,game_function_calls=False,heap_scan=False,automatic_retry=False,combat_data_collected=False,user_reported_account_id='0356083817',numeric_account_id_verified=False)
    handle=None
    try:
        evidence=Path(__file__).resolve().parents[1]/'logs_research/readonly_dict_native_api_20261024/probe_result.json'
        if hashlib.sha256(evidence.read_bytes()).hexdigest()!='b126d4964b19b755fd6c2793bf584bf93fc6fce5cd966fc08c21d5bde62d2aa6':raise c.ProbeFailure('dict_layout_evidence_identity')
        evidence=Path(__file__).resolve().parents[1]/'logs_research/readonly_dict_get_layout_20261024/probe_result.json'
        if hashlib.sha256(evidence.read_bytes()).hexdigest()!='eea791ed718b3cf0c18261fc5caf02c95836cd5bcca1678619b649f7aaf85bc6':raise c.ProbeFailure('dict_layout_evidence_identity')
        api=api or c.common.ExactWindowsReadOnly();handle=c.playerloc.attach(pid,root,pe,api,r);image=api.image_path(handle)
        if c.common.ntpath.normcase(c.common.ntpath.normpath(image))!=c.common.ntpath.normcase(c.common.ntpath.normpath(str(pe.path))):raise c.ProbeFailure('path_identity')
        base=api.main_module(handle,image);s=c.PveSession(api,handle,r)
        seed,globals_ptr,G,player=c.playerloc.locate(s,base,pe,r)
        localid=named(s,player,'id',seed);r['local_player_id']=w.scalar(s,localid)
        v=s.lookup(globals_ptr,'package',seed)
        for key in ('loaded','hexm.client.entities.server.player_avatar'):v=named(s,v,key,seed)
        r['server_player_module']=v
        v=named(s,v,'PlayerAvatar',seed);r['server_player_class']=v
        singleton=named(s,v,'__instance',seed);r['server_singleton']=singleton
        singleton_id=named(s,v,'__instance_id',seed);r['server_singleton_id']=w.scalar(s,singleton_id)
        if singleton['type'] in ('nil','missing'):raise c.ProbeFailure('server_singleton_absent')
        ownid=named(s,singleton,'id',seed);r['server_player_id']=w.scalar(s,ownid)
        if r['server_player_id']!=r['local_player_id'] or r['server_singleton_id']!=r['local_player_id']:raise c.ProbeFailure('server_local_identity_mismatch')
        r['server_identity_matches_local']=True
        r['server_pve_method']={key:named(s,singleton,key,seed) for key in ('rpc_dungeon_show_statistic','get_dungeon_combat_stat_data')}
        cache=named(s,singleton,c.CACHE_KEY,seed);r['pve_cache']=cache
        if cache['type']=='table' or cache.get('tag')==0x4a:
            r['pve_cache_fields']={key:named(s,cache,key,seed) for key in ('stat_type','time_cost','statistic','combat_stat')}
            # Only three predefined PVE fields, no object/heap enumeration.
            r['pve_cache_primitive_fields']={key:w.scalar(s,val) for key,val in r['pve_cache_fields'].items() if val['type'] in ('number','integer','string','boolean')}
            snap=PveSnapshot(s);r['pve_snapshot']={key:snap.read(val) for key,val in r['pve_cache_fields'].items() if val['type'] not in ('nil','missing')}
            r['pve_cache_payload_read']=True
            r['combat_data_collected']=r['pve_cache_primitive_fields'].get('stat_type')==2 and r['pve_cache_primitive_fields'].get('time_cost',0)>0
        r.update(read_ui_settlement(s,G,seed))
        r['status']=SUCCESS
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
        pe=c.common.PE(Path(a.game_root)/'Engine/Binaries/Win64r/yysls.exe');r=execute_once(a.pid,a.game_root,probe_fn=lambda pid,root:collect(pid,root,pe));r['scope']='Own debug disabled; exact evidenced server PlayerAvatar singleton and PVE cache; no writes, hook or game calls.';json.dump(r,f,ensure_ascii=False,indent=2)
    print(json.dumps({'status':r['status']}));return 0 if r['status']==SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
