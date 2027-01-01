"""Bounded external read of the selected main player's PVE cache only.
No remote execution, writes, hook, injection, heap scan, or privilege enabling.
"""
from pathlib import Path
import sys, json, argparse, datetime, hashlib
sys.path.insert(0, str(Path(__file__).resolve().parent))
import inspect_readonly_lua_globals as lua
import inspect_readonly_player_class as playerloc
from probe_process_readonly import ProbeFailure
from probe_readonly_without_debug import execute_once
common=lua.common
SUCCESS='pve_cache_inspected'
EVIDENCE_SHA='743f9e373cce04ab99195f5f453190a48fe2fc32477f4a961dd3a34b7ff097d8'
CACHE_KEY='_dungeon_combat_stat_data'
EXPECTED_ACCOUNT_ID='0356083817'

class PveSession(lua.Session):
    def map_lookup(self, address, key, seed, gc_tag=0x1a):
        b=self.read(address,40)
        if b[8]!=gc_tag or b[20]>24:
            raise ProbeFailure('custom_map_layout')
        count=1<<b[20];nodes=int.from_bytes(b[24:32],'little')
        index=lua.lua_hash(key,seed)&(count-1);seen=set()
        for _ in range(128):
            if index in seen or not 0<=index<count:raise ProbeFailure('custom_map_chain')
            seen.add(index);node=self.read(nodes+index*24,24)
            if node[9]==0x44:
                p=int.from_bytes(node[16:24],'little')
                if self.string(p,key)==key:return lua.value(node)
            delta=int.from_bytes(node[12:16],'little',signed=True)
            if not delta:return {'type':'missing','lookup':'instance_own_fields_only'}
            index+=delta
        raise ProbeFailure('custom_map_chain_bound')

    def instance_lookup(self,address,key,seed):
        b=self.read(address,48)
        if b[8]!=12 or b[24]!=0x4b or b[40]!=0x5a:
            raise ProbeFailure('custom_instance_layout')
        klass=int.from_bytes(b[16:24],'little')
        if self.read(klass,9)[8]!=11:raise ProbeFailure('custom_instance_class_tag')
        return self.map_lookup(int.from_bytes(b[32:40],'little'),key,seed)


def collect(pid,root,pe,api=None):
    r={'pid':pid,'timestamp':datetime.datetime.now().astimezone().isoformat(),'status':'preflight',
       'read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0,
       'maximum_read_bytes':lua.MAX_BYTES,'maximum_read_calls':lua.MAX_CALLS,
       'handle_closed':None,'target_writes':False,'injection_or_hook':False,
       'game_function_calls':False,'heap_scan':False,'automatic_retry':False,
       'combat_data_collected':False,'expected_account_id':EXPECTED_ACCOUNT_ID,'user_reported_account_id':EXPECTED_ACCOUNT_ID,'account_id_source':'user_statement_not_runtime_verified',
       'numeric_account_id_verified':False,'scope':'Exact main-player PVE cache only; no PVP lookup.'}
    handle=None
    try:
        ev=Path(__file__).resolve().parents[1]/'logs_research/readonly_instance_property_accessor_20261024/probe_result.json'
        if hashlib.sha256(ev.read_bytes()).hexdigest()!=EVIDENCE_SHA:raise ProbeFailure('layout_evidence_identity')
        api=api or common.ExactWindowsReadOnly();handle=playerloc.attach(pid,root,pe,api,r)
        image=api.image_path(handle)
        if common.ntpath.normcase(common.ntpath.normpath(image))!=common.ntpath.normcase(common.ntpath.normpath(str(pe.path))):raise ProbeFailure('path_identity')
        base=api.main_module(handle,image);r['main_image_base']=hex(base);s=PveSession(api,handle,r)
        seed,globals_ptr,G,player=playerloc.locate(s,base,pe,r);r['player']=player
        if player.get('tag')!=0x4c:raise ProbeFailure('custom_player_type')
        entity=s.lookup(int(G['pointer'],16),'main_player_id',seed)
        if entity['type']=='string':r['main_player_entity_id']=s.string(int(entity['pointer'],16))
        loaded=s.lookup(globals_ptr,'package',seed)
        if loaded['type']!='table':raise ProbeFailure('package_table')
        loaded=s.lookup(int(loaded['pointer'],16),'loaded',seed)
        if loaded['type']!='table':raise ProbeFailure('package_loaded_table')
        consts=s.lookup(int(loaded['pointer'],16),'hexm.common.consts.dungeon_consts',seed)
        r['dungeon_constants_module']=consts
        if consts['type']=='table':
            r['dungeon_stat_types']={k:s.lookup(int(consts['pointer'],16),k,seed) for k in ('STAT_DETAIL','STAT_TICK','STAT_JIESUAN')}
        obj=s.read(int(player['pointer'],16),48);klass=int.from_bytes(obj[16:24],'little');chain=[]
        for _ in range(16):
            kb=s.read(klass,64)
            if kb[8]!=11:raise ProbeFailure('class_tag')
            method=s.map_lookup(int.from_bytes(kb[56:64],'little'),'rpc_dungeon_show_statistic',seed)
            chain.append({'class':hex(klass),'method':method})
            if method['type'] not in ('nil','missing'):break
            parent=lua.value(kb[40:56])
            if parent['type']=='nil':break
            if parent.get('tag')!=0x4b:raise ProbeFailure('class_base_tag')
            klass=int(parent['pointer'],16)
        r['pve_method_positive_control']=chain
        r['instance_identity_control']={}
        for identity_key in ('id','_entity_id'):
            iv=s.instance_lookup(int(player['pointer'],16),identity_key,seed)
            if iv['type']=='string':iv['text']=s.string(int(iv['pointer'],16))
            r['instance_identity_control'][identity_key]=iv
        r['pve_instance_methods']={key:s.instance_lookup(int(player['pointer'],16),key,seed) for key in ('rpc_dungeon_show_statistic','get_dungeon_combat_stat_data')}
        r['class_names']=[]
        for cl in chain:
            name=lua.value(s.read(int(cl['class'],16)+0x18,16))
            if name['type']=='string':name['text']=s.string(int(name['pointer'],16))
            r['class_names'].append(name)
        cache=s.instance_lookup(int(player['pointer'],16),CACHE_KEY,seed);r['pve_cache']=cache
        if cache['type']=='table':
            r['pve_cache_fields']={k:s.lookup(int(cache['pointer'],16),k,seed) for k in ('stat_type','time_cost','statistic','combat_stat')}
        r['status']=SUCCESS
    except ProbeFailure as exc:r.update(status='stopped_on_failure',failed_operation=exc.operation,win32_error=exc.code,error_detail=exc.detail)
    except Exception as exc:r.update(status='unexpected_error_no_retry',error_type=type(exc).__name__,error_detail=str(exc))
    finally:
        if handle is not None:
            try:api.close(handle);r['handle_closed']=True
            except Exception as exc:r.update(status='stopped_on_failure',handle_close_error=str(exc))
    return r

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--pid',type=int,required=True);p.add_argument('--game-root',required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    with a.out.open('x',encoding='utf-8') as f:
        pe=common.PE(Path(a.game_root)/'Engine/Binaries/Win64r/yysls.exe')
        r=execute_once(a.pid,a.game_root,probe_fn=lambda pid,root:collect(pid,root,pe))
        r['scope']='Own debug disabled; exact known main-player PVE cache path, no game calls or modifications.'
        json.dump(r,f,ensure_ascii=False,indent=2)
    print(json.dumps({'status':r['status']}));return 0 if r['status']==SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
