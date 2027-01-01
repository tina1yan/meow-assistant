"""One bounded read of statically evidenced PVE detail roots; no target calls."""
from pathlib import Path
import sys,json,argparse,time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_cache as w
import inspect_readonly_pve_cache as c
from probe_readonly_without_debug import execute_once
from pve_live_detail_paths import read_local_detail
from watch_readonly_pve_target_buffs import class_names

class DeadlineSession(c.PveSession):
 def __init__(self,*args,**kwargs):
  super().__init__(*args,**kwargs);self.deadline=time.monotonic()+6
 def read(self,address,size):
  if time.monotonic()>=self.deadline:raise c.ProbeFailure('preflight_time_budget',detail='6 second named-read deadline; no retry')
  return super().read(address,size)

def read_fake_server_candidates(s,target,seed):
 # _get_fake_server is compiler-verified to return self.fake_server.
 # NPC imp_attr main.5 PCs 59/60 and 68/69 access fs.local_prop.attr,
 # NOT self.local_prop.attr. Missing own fields never imply absent native data.
 def value(obj,key):return a.optional(s,obj,key,seed)
 def scalar(obj,key):return w.scalar(s,value(obj,key))
 fs=value(target,'fake_server')
 out={'source':'locked_npc.fake_server','root_type':fs,
      'runtime_schema_verified':False,'kill_signal_verified':False}
 if not a.exists(fs):
  out['status']='fake_server_own_field_unavailable';return out
 if fs.get('tag') not in (0x4a,0x4c,0x5a) and fs.get('type')!='table':
  out['status']='unsupported_fake_server_not_expanded';return out
 attr=value(fs,'attr');prop=value(fs,'local_prop')
 local_attr=value(prop,'attr') if a.exists(prop) else {'type':'missing'}
 out.update(status='raw_candidates_only',attr_type=attr,local_prop_type=prop,local_attr_type=local_attr,
            candidate_attr_hp=scalar(attr,'HP') if a.exists(attr) else None,
            candidate_local_prop_hp=scalar(local_attr,'HP') if a.exists(local_attr) else None)
 return out

def read_precombat_baseline(s,ctx,space):
 seed=ctx['seed'];player=ctx['player']
 def value(obj,key):return a.optional(s,obj,key,seed)
 def scalar(obj,key):return w.scalar(s,value(obj,key))
 out={'timestamp':w.now(),'space_id':scalar(space,'_space_id'),
      'combat_signal_verified':False,'kill_signal_verified':False,
      'note':'Raw candidates only. No battle-state/death inference from missing fields.'}
 combat=value(player,'combat')
 out['local_player']={'combat_type':combat,'candidate_in_battle':scalar(combat,'in_battle') if a.exists(combat) else None}
 locked=value(player,'_locked_target_id')
 out['locked_target_type']=locked
 if locked.get('type')!='string':
  out['target_status']='no_locked_target';return out
 target_id=w.scalar(s,locked)
 if target_id==a.EXPECTED_ENTITY:
  out['target_status']='self_target_not_inspected';return out
 entities=value(space,'_entities');target=value(entities,target_id)
 if not a.exists(target):
  out['target_status']='locked_target_not_present';return out
 names=class_names(s,target)
 if 'Npc' not in names:
  out['target_status']='not_npc_not_inspected';return out
 if scalar(target,'id')!=target_id:raise c.ProbeFailure('precombat_target_identity_mismatch')
 combat=value(target,'combat');prop=value(target,'local_prop');attr=value(prop,'attr')
 out['target_status']='npc_candidates_read'
 out['target']={'entity':target_id,'classes':names,'combat_type':combat,'local_prop_type':prop,'attr_type':attr,
                'candidate_in_battle':scalar(combat,'in_battle') if a.exists(combat) else None,
                'candidate_hp':scalar(attr,'HP') if a.exists(attr) else None,
                'fake_server_candidates':read_fake_server_candidates(s,target,seed)}
 return out

def read_engine_space_getter_metadata(s,obj,seed):
 # Exact statically evidenced method only. Never call it or enumerate members.
 if obj.get('tag')!=0x4c:return {'status':'not_instance'}
 raw=s.read(int(obj['pointer'],16),32)
 if raw[8]!=12 or raw[24]!=0x4b:raise c.ProbeFailure('engine_getter_instance_layout')
 klass=int.from_bytes(raw[16:24],'little');seen=set();chain=[]
 for _ in range(12):
  if klass in seen:raise c.ProbeFailure('engine_getter_class_cycle')
  seen.add(klass);raw=s.read(klass,72)
  if raw[8]!=11 or raw[64]!=0x5a:raise c.ProbeFailure('engine_getter_class_layout')
  name=w.scalar(s,c.lua.value(raw[24:40]));base=c.lua.value(raw[40:56])
  method=s.map_lookup(int.from_bytes(raw[56:64],'little'),'get_engine_space_data',seed)
  row={'class_name':name,'method_type':method};chain.append(row)
  if a.exists(method):
   if method.get('tag')==0x16:row['native_function_pointer']=method['pointer']
   elif method.get('tag')==0x66:
    closure=s.read(int(method['pointer'],16),40)
    if closure[8]!=0x26:raise c.ProbeFailure('engine_getter_closure_layout')
    row['native_function_pointer']=hex(int.from_bytes(closure[32:40],'little'))
   return {'status':'method_metadata_only','chain':chain,'game_function_called':False}
  if base['type']=='nil':return {'status':'named_method_not_found','chain':chain}
  if base.get('tag')!=0x4b:raise c.ProbeFailure('engine_getter_class_base_type')
  klass=int(base['pointer'],16)
 return {'status':'class_limit_reached','chain':chain}

def inspect_context(s,ctx):
 seed=ctx['seed'];G=ctx['game_globals'];space=a.optional(s,G,'space',seed)
 sid=w.scalar(s,a.optional(s,space,'dungeon_sid',seed))
 out={'local_entity_id':a.EXPECTED_ENTITY,'dungeon_sid':sid,'pve_only':True,'roots':{}}
 # No combat/player details outside the already authorized PVE dungeon.
 if sid!=25:return {**out,'scope_status':'outside_allowlisted_pve_no_combat_read'}
 out['roots']['local_space_data']=read_local_detail(s,space,seed)
 out['precombat_baseline']=read_precombat_baseline(s,ctx,space)
 out['engine_space_getter_metadata']=read_engine_space_getter_metadata(s,ctx['server_player'],seed)
 out['unresolved_native_space_data']=True
 out['note']='dungeon_entity is a separate API result, not a verified engine-space-data root; no guessed traversal'
 after=a.optional(s,G,'space',seed)
 if after!=space or w.scalar(s,a.optional(s,space,'dungeon_sid',seed))!=25:raise c.ProbeFailure('pve_scope_changed')
 return out

def main():
 p=argparse.ArgumentParser();p.add_argument('--pid',type=int,required=True);p.add_argument('--game-root',required=True);p.add_argument('--out',type=Path,required=True);args=p.parse_args()
 args.out.parent.mkdir(parents=True,exist_ok=True)
 original=a.inspect_context;original_session=c.PveSession;a.inspect_context=inspect_context;c.PveSession=DeadlineSession
 try:
  pe=c.common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe')
  result=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:a.collect(pid,root,pe))
 finally:a.inspect_context=original;c.PveSession=original_session
 with args.out.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
 g=result.get('game_probe') or result;print(json.dumps({'status':result.get('status'),'probe_status':g.get('status'),'context':g.get('context'),'operation':g.get('failed_operation'),'error':g.get('error_detail')},ensure_ascii=False))
 return 0 if g.get('status')=='pve_attribution_paths_inspected' else 2
if __name__=='__main__':raise SystemExit(main())
