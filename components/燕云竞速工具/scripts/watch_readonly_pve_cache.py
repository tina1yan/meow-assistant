"""Finite, external read-only PVE cache watcher. No target execution or writes.
A supplied entity pins a session; None discovers agreeing local/server identity. Stops on failure.
"""
from pathlib import Path
import sys, json, argparse, datetime, time, hashlib, math
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_readonly_pve_cache as cachemod
lua=cachemod.lua;common=cachemod.common;playerloc=cachemod.playerloc
ProbeFailure=cachemod.ProbeFailure
from probe_readonly_without_debug import execute_once
from probe_process_readonly import parse_pe_header
PREFLIGHT_SHA='42052f1d66a0d466bc84869070630eca110bf33bdff58de45f61e3152695b3e2'
PREFLIGHT_RELATIVE='logs_research/readonly_player_0356083817_preflight_20261024/probe_result.json'
POLL_SECONDS=2
DURATION_SECONDS=1800
MAX_POLLS=901
TOTAL_BYTES=16*1024*1024
TOTAL_CALLS=65000
MAX_TABLE_NODES=2048
MAX_ARRAY=256
MAX_ENTRIES=512
MAX_TABLES=64
MAX_DEPTH=6


def now():return datetime.datetime.now().astimezone().isoformat()

def scalar(s,v):
    kind=v['type']
    if kind in ('nil','missing'):return None
    if kind in ('integer','number','boolean'):
        x=v['value']
        if isinstance(x,float) and not math.isfinite(x):raise ProbeFailure('nonfinite_pve_number')
        return x
    if kind=='string':return s.string(int(v['pointer'],16))
    return {'unexpanded_type':kind,'tag':v.get('tag')}

class WatchSession(cachemod.PveSession):
    def __init__(self,api,handle,report,total):
        super().__init__(api,handle,report);self.total=total
    def read(self,address,size):
        if self.total['requested_bytes']+self.report['requested_bytes']+size>TOTAL_BYTES or self.total['read_calls_attempted']+self.report['read_calls_attempted']>=TOTAL_CALLS:
            raise ProbeFailure('watch_total_budget')
        return super().read(address,size)

class Snapshot:
    def __init__(self,s):self.s=s;self.active=set();self.entries=0;self.tables=0
    def read(self,v,depth=0):
        if v['type']!='table':return scalar(self.s,v)
        if depth>MAX_DEPTH:raise ProbeFailure('pve_snapshot_depth')
        address=int(v['pointer'],16)
        if address in self.active:raise ProbeFailure('pve_snapshot_cycle')
        self.tables+=1
        if self.tables>MAX_TABLES:raise ProbeFailure('pve_snapshot_tables')
        t=self.s.table(address);count=1<<t['lognodes']
        if count>MAX_TABLE_NODES or t['alimit']>MAX_ARRAY:raise ProbeFailure('pve_snapshot_table_bound')
        self.active.add(address);out={'array':[],'entries':[]}
        if t['alimit']:
            a=self.s.read(t['array'],t['alimit']*16)
            for j in range(t['alimit']):
                vv=lua.value(a[j*16:(j+1)*16])
                if vv['type']!='nil':
                    self.bump();out['array'].append({'index':j+1,'value':self.read(vv,depth+1)})
        data=self.s.read(t['nodes'],count*24)
        for j in range(count):
            n=data[j*24:(j+1)*24];vv=lua.value(n)
            if vv['type']=='nil':continue
            if n[9] not in (0x44,0x54,3,19,1,17):raise ProbeFailure('pve_snapshot_key_type')
            key=scalar(self.s,lua.value(n[16:24]+bytes([n[9]])+bytes(7)))
            self.bump();out['entries'].append({'key':key,'value':self.read(vv,depth+1)})
        if self.s.table(address)!=t:raise ProbeFailure('pve_snapshot_table_changed')
        self.active.remove(address)
        return out
    def bump(self):
        self.entries+=1
        if self.entries>MAX_ENTRIES:raise ProbeFailure('pve_snapshot_entry_bound')


def inspect_current(s,base,pe,expected):
    seed,globals_ptr,G,player=playerloc.locate(s,base,pe,s.report)
    if player.get('tag')!=0x4c:raise ProbeFailure('custom_player_type')
    gptr=int(G['pointer'],16)
    eid=s.lookup(gptr,'main_player_id',seed)
    if eid['type']!='string':raise ProbeFailure('main_entity_id_type')
    eid=s.string(int(eid['pointer'],16))
    if not eid or len(eid)>128 or eid.strip()!=eid:raise ProbeFailure('main_entity_id_invalid')
    if expected is not None and eid!=expected:raise ProbeFailure('main_entity_changed',detail='Current session identity changed; recording refused.')
    ptr=int(player['pointer'],16)
    own=s.instance_lookup(ptr,'id',seed)
    if own['type']!='string' or s.string(int(own['pointer'],16))!=eid:raise ProbeFailure('instance_identity_control')
    # Local avatar is presentation-only. Resolve its matching server singleton.
    from inspect_readonly_server_pve import named
    v=s.lookup(globals_ptr,'package',seed)
    for key in ('loaded','hexm.client.entities.server.player_avatar','PlayerAvatar','__instance'):
        v=named(s,v,key,seed)
    server=v
    if server.get('tag')!=0x4c:raise ProbeFailure('server_player_type')
    sid=named(s,server,'id',seed)
    if sid['type']!='string' or s.string(int(sid['pointer'],16))!=eid:raise ProbeFailure('server_local_identity_mismatch')
    v=named(s,server,cachemod.CACHE_KEY,seed)
    context={'seed':seed,'globals':globals_ptr,'player':player,'entity_id':eid,'cache':v,'server_player':server,'game_globals':G}
    return context


def load_stat_types(s,globals_ptr,seed):
    v=s.lookup(globals_ptr,'package',seed)
    for key in ('loaded','hexm.common.consts.dungeon_consts'):
        if v['type']!='table':raise ProbeFailure('dungeon_consts_path')
        v=s.lookup(int(v['pointer'],16),key,seed)
    if v['type']!='table':raise ProbeFailure('dungeon_consts_type')
    result={}
    for name in ('STAT_DETAIL','STAT_TICK','STAT_JIESUAN'):
        x=s.lookup(int(v['pointer'],16),name,seed)
        if x['type']!='integer':raise ProbeFailure('dungeon_stat_constant_type')
        result[name]=x['value']
    if len(set(result.values()))!=3:raise ProbeFailure('dungeon_stat_constant_duplicate')
    return result


def capture(s,ctx,types):
    v=ctx['cache']
    if v['type'] in ('missing','nil'):return None
    from inspect_readonly_server_pve import named,PveSnapshot
    if v['type']!='table' and v.get('tag')!=0x4a:raise ProbeFailure('pve_cache_unvalidated_type',detail=json.dumps(v))
    seed=ctx['seed']
    mode=named(s,v,'stat_type',seed)
    if mode['type']!='integer' or mode['value'] not in types.values():raise ProbeFailure('pve_cache_unvalidated_stat_type')
    snap=PveSnapshot(s)
    out={'stat_type':mode['value'],'fields':{}}
    for key in ('time_cost','statistic','combat_stat'):
        item=named(s,v,key,seed)
        if item['type'] not in ('nil','missing'):out['fields'][key]=snap.read(item)
    if named(s,v,'stat_type',seed)!=mode:raise ProbeFailure('pve_stat_type_changed')
    return out


def watch(pid,root,pe,outdir,seconds=DURATION_SECONDS,interval=POLL_SECONDS,api=None,clock=time.monotonic,sleep=time.sleep,write_status=None):
    r={'pid':pid,'timestamp':now(),'status':'preflight','read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0,
       'handle_closed':None,'target_writes':False,'injection_or_hook':False,'game_function_calls':False,
       'heap_scan':False,'automatic_retry':False,'poll_interval_seconds':interval,'duration_seconds':seconds,
       'maximum_polls':MAX_POLLS,'maximum_read_bytes':TOTAL_BYTES,'maximum_read_calls':TOTAL_CALLS,
       'polls':0,'snapshots':[],'expected_numeric_account_id':cachemod.EXPECTED_ACCOUNT_ID,'user_reported_account_id':cachemod.EXPECTED_ACCOUNT_ID,'account_id_source':'user_statement_not_runtime_verified','numeric_account_id_verified':False,
       'combat_data_collected':False,'settlement_validated':False,'rdps_supported':False,'collection_path_version':'server_singleton_dict_v2'}
    handle=None
    def status(state,**fields):
        msg={'timestamp':now(),'status':state,'collector_pid':__import__('os').getpid(),
             'game_pid':pid,'polls':r['polls'],'reads':r['read_calls_attempted'],
             'bytes':r['bytes_transferred'],'snapshots':len(r['snapshots']),
             'expected_entity_id':r.get('expected_entity_id'),'deadline':r.get('deadline'),
             'user_reported_account_id':cachemod.EXPECTED_ACCOUNT_ID,'account_id_source':'user_statement_not_runtime_verified',
             'numeric_account_id_verified':False,'target_writes':False,'hook_or_injection':False,'collection_path_version':'server_singleton_dict_v2',**fields}
        if write_status:write_status(msg)
        else:(outdir/'watch_status.json').write_text(json.dumps(msg,indent=2,ensure_ascii=False),encoding='utf-8')
    try:
        if not 0<seconds<=DURATION_SECONDS or not 1<=interval<=10:raise ProbeFailure('watch_duration_bound')
        prepath=Path(__file__).resolve().parents[1]/PREFLIGHT_RELATIVE
        raw=prepath.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=PREFLIGHT_SHA:raise ProbeFailure('preflight_identity')
        pre=json.loads(raw)['game_probe']
        if pre.get('user_reported_account_id')!=cachemod.EXPECTED_ACCOUNT_ID:raise ProbeFailure('preflight_account_label_mismatch')
        expected=pre['main_player_entity_id'];r['expected_entity_id']=expected
        if pre['status']!=cachemod.SUCCESS or not pre['handle_closed'] or pre['instance_identity_control']['id']['text']!=expected:raise ProbeFailure('preflight_controls')
        ev=Path(__file__).resolve().parents[1]/'logs_research/readonly_instance_property_accessor_20261024/probe_result.json'
        if hashlib.sha256(ev.read_bytes()).hexdigest()!=cachemod.EVIDENCE_SHA:raise ProbeFailure('layout_evidence_identity')
        api=api or common.ExactWindowsReadOnly();handle=playerloc.attach(pid,root,pe,api,r)
        image=api.image_path(handle)
        if common.ntpath.normcase(common.ntpath.normpath(image))!=common.ntpath.normcase(common.ntpath.normpath(str(pe.path))):raise ProbeFailure('path_identity')
        base=api.main_module(handle,image);r['main_image_base']=hex(base)
        start=clock();r['deadline']=(datetime.datetime.now().astimezone()+datetime.timedelta(seconds=seconds)).isoformat()
        types=None;previous=None;stable_count=0;last_saved=None
        for index in range(MAX_POLLS):
            if index and clock()-start>=seconds:break
            if r['requested_bytes']>=TOTAL_BYTES or r['read_calls_attempted']>=TOTAL_CALLS:raise ProbeFailure('watch_total_budget')
            local={'read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0}
            try:
                s=WatchSession(api,handle,local,r);ctx=inspect_current(s,base,pe,expected)
                if types is None:types=load_stat_types(s,ctx['globals'],ctx['seed']);r['dungeon_stat_types']=types
                sample=capture(s,ctx,types)
                from inspect_readonly_server_pve import read_ui_settlement
                ui=read_ui_settlement(s,ctx['game_globals'],ctx['seed']) if 'game_globals' in ctx else {}
                if ui.get('ui_settlement_data_collected'):
                    if sample is None:sample={'stat_type':None,'fields':{}}
                    sample['ui_settlement_fields']=ui.get('ui_settlement_fields',{})
                    sample['ui_settlement_candidate']=True
                    sample['ui_settlement_kwargs']=ui.get('ui_settlement_kwargs',{})
                # Re-resolve entity/cache path before accepting a sampled payload.
                after=inspect_current(s,base,pe,expected)
                if after['player']!=ctx['player'] or after['cache']!=ctx['cache'] or after.get('server_player')!=ctx.get('server_player'):raise ProbeFailure('pve_snapshot_root_changed')
            finally:
                for k in ('read_calls_attempted','requested_bytes','bytes_transferred'):r[k]+=local[k]
            r['polls']+=1
            if sample is None:
                previous=None;stable_count=0;status('armed_waiting_for_pve_cache')
            else:
                encoded=json.dumps(sample,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode('utf-8')
                digest=hashlib.sha256(encoded).hexdigest()
                stable_count=stable_count+1 if digest==previous else 1;previous=digest
                status('observing_pve_cache',stat_type=sample['stat_type'],stable_observations=stable_count)
                if stable_count>=2 and digest!=last_saved:
                    if len(r['snapshots'])>=60:raise ProbeFailure('snapshot_count_bound')
                    final=sample['stat_type']==types['STAT_JIESUAN']
                    payload={'timestamp':now(),'entity_id':expected,'user_reported_account_id':cachemod.EXPECTED_ACCOUNT_ID,'account_id_source':'user_statement_not_runtime_verified','numeric_account_id_verified':False,
                             'source':'package.loaded[hexm.client.entities.server.player_avatar].PlayerAvatar.__instance._dungeon_combat_stat_data','two_equal_observations':True,
                             'final_settlement_candidate':final,'rdps_supported':False,'data':sample}
                    path=outdir/('pve_snapshot_%03d.json'%(len(r['snapshots'])+1))
                    with path.open('x',encoding='utf-8') as f:json.dump(payload,f,indent=2,ensure_ascii=False)
                    r['snapshots'].append({'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'stat_type':sample['stat_type']})
                    last_saved=digest;r['pve_payload_captured']=True;r['combat_data_collected']=bool(final or sample.get('ui_settlement_candidate'))
                    if final or sample.get('ui_settlement_candidate'):
                        r['status']='pve_settlement_candidate_captured' if final else 'pve_ui_settlement_candidate_captured'
                        r['settlement_validated']=False
                        status(r['status'],snapshot=str(path.resolve()),note='Needs comparison with in-game settlement; no DPS/rDPS claims.')
                        return r
            remaining=seconds-(clock()-start)
            if remaining<=0:break
            sleep(min(interval,remaining))
        r['status']='watch_expired_no_final_settlement';status(r['status'])
    except ProbeFailure as exc:
        r.update(status='stopped_on_failure',failed_operation=exc.operation,win32_error=exc.code,error_detail=exc.detail)
        status(r['status'],failed_operation=exc.operation,error_detail=exc.detail)
    except Exception as exc:
        r.update(status='unexpected_error_no_retry',error_type=type(exc).__name__,error_detail=str(exc));status(r['status'],error_detail=str(exc))
    finally:
        if handle is not None:
            try:api.close(handle);r['handle_closed']=True
            except Exception as exc:r.update(status='stopped_on_failure',handle_close_error=str(exc))
        r['finished_at']=now()
        status(r['status'],handle_closed=r['handle_closed'],finished_at=r['finished_at'])
    return r


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--pid',required=True,type=int);p.add_argument('--game-root',required=True);p.add_argument('--out',required=True,type=Path);p.add_argument('--seconds',type=int,default=DURATION_SECONDS);a=p.parse_args()
    with a.out.open('x',encoding='utf-8') as f:
        pe=common.PE(Path(a.game_root)/'Engine/Binaries/Win64r/yysls.exe')
        r=execute_once(a.pid,a.game_root,probe_fn=lambda pid,root:watch(pid,root,pe,a.out.parent,seconds=a.seconds))
        r['scope']='One finite PVE watch; own debug disabled; named heap structures only, no scan/writes/hook/game execution.'
        json.dump(r,f,ensure_ascii=False,indent=2)
    print(json.dumps({'status':r['status']}));return 0 if r['status'] in ('pve_settlement_candidate_captured','pve_ui_settlement_candidate_captured','watch_expired_no_final_settlement') else 2
if __name__=='__main__':raise SystemExit(main())
