"""One finite post-restart validation; no combat payload, calls, hooks or writes.
Verify new process creation/image, exact saved code hashes, fresh root invariants,
allowlisted own avatar identity and exact getter body. No old heap pointers.
"""
from pathlib import Path
import sys,json,hashlib,argparse,time,ctypes
from ctypes import wintypes
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1])]
import inspect_readonly_pve_live_paths as live
import inspect_readonly_pve_method_body as method
from probe_readonly_without_debug import execute_once
from yylogs.runtime_paths import evidence_path
ROOT=Path(__file__).resolve().parents[1]
PLAN=ROOT/'logs_research/postpatch_0356083817_20261024/code_anchor_plan.json'
IDENTITY=ROOT/'logs_research/postpatch_0356083817_20261024/process_identity_precisionfix.json'
c=live.c;a=live.a;w=live.w
MAX_BYTES=65536
MAX_CALLS=1024
SUCCESS='postpatch_identity_layout_verified_no_combat_read'

def load_plan():
 plan=json.loads(PLAN.read_text('utf-8'))
 if not 1<=len(plan['ranges'])<=4 or sum(x['bytes'] for x in plan['ranges'])>5000:
  raise c.ProbeFailure('postpatch_plan_bound')
 for row in plan['ranges']:
  raw=evidence_path(row['evidence_file'],ROOT).read_bytes()
  if hashlib.sha256(raw).hexdigest()!=row['evidence_sha256']:raise c.ProbeFailure('postpatch_evidence_hash')
  saved=json.loads(raw)['game_probe']
  sample=next(x for x in saved['samples'] if x['label']==row['label'])
  if not saved['handle_closed'] or int(sample['rva'],16)!=row['rva'] or sample['bytes']!=row['bytes'] or sample['sha256']!=row['expected_sha256']:
   raise c.ProbeFailure('postpatch_evidence_plan')
 return plan

class Session(c.PveSession):
 def __init__(self,*args,**kwargs):super().__init__(*args,**kwargs);self.deadline=time.monotonic()+6
 def read(self,address,size):
  if time.monotonic()>=self.deadline:raise c.ProbeFailure('postpatch_deadline')
  if self.report['read_calls_attempted']>=MAX_CALLS or self.report['requested_bytes']+size>MAX_BYTES:raise c.ProbeFailure('postpatch_read_budget')
  return super().read(address,size)

def verify_live_anchors(s,base,plan):
 result=[]
 for row in plan['ranges']:
  digest=hashlib.sha256(s.read(base+row['rva'],row['bytes'])).hexdigest()
  if digest!=row['expected_sha256']:raise c.ProbeFailure('postpatch_live_code_changed',detail=row['label'])
  result.append({'label':row['label'],'rva':hex(row['rva']),'bytes':row['bytes'],'sha256':digest,'matches':True})
 return result

def creation_ticks(api,handle):
 fn=api.kernel.GetProcessTimes
 fn.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4;fn.restype=wintypes.BOOL
 values=[wintypes.FILETIME() for _ in range(4)]
 if not fn(handle,*(ctypes.byref(v) for v in values)):api.fail('GetProcessTimes')
 v=values[0];return str((v.dwHighDateTime<<32)+v.dwLowDateTime+504911232000000000)

def inspect_context(s,ctx):
 seed=ctx['seed'];space=a.optional(s,ctx['game_globals'],'space',seed)
 sid=w.scalar(s,a.optional(s,space,'dungeon_sid',seed))
 meta=live.read_engine_space_getter_metadata(s,ctx['server_player'],seed)
 if meta['status']!='method_metadata_only':raise c.ProbeFailure('postpatch_getter_not_resolved')
 body=method.read_body(s,meta['chain'][-1]['method_type'])
 if body.get('status')!='exact_static_verified_body_read_not_executed':raise c.ProbeFailure('postpatch_getter_body_unverified')
 if a.optional(s,ctx['game_globals'],'space',seed)!=space:raise c.ProbeFailure('postpatch_scene_changed')
 return {'account':'0356083817','numeric_account_id_verified':False,'own_entity_id':ctx['entity_id'],'expected_entity_matches':ctx['entity_id']==a.EXPECTED_ENTITY,'dungeon_sid':sid,'in_allowlisted_pve':sid==25,'getter_body':body,'runtime_skill_schema_verified':False,'fight_link_verified':False,'full_encounter_recording_ready':False,'combat_payload_read':False,'active_menu_scripts_verified':False}

def collect(pid,root,pe,identity,plan,api=None):
 r={'pid':pid,'timestamp':w.now(),'status':'preflight','read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0,'handle_closed':None,'target_writes':False,'injection_or_hook':False,'game_function_calls':False,'heap_scan':False,'automatic_retry':False,'combat_payload_read':False,'old_heap_pointers_reused':False,'maximum_read_bytes':MAX_BYTES,'maximum_read_calls':MAX_CALLS}
 handle=None
 try:
  if pid!=identity['game_pid'] or hashlib.sha256(pe.data).hexdigest()!=plan['selected_image_sha256']:raise c.ProbeFailure('postpatch_static_identity')
  api=api or c.common.ExactWindowsReadOnly();handle=c.playerloc.attach(pid,root,pe,api,r)
  if creation_ticks(api,handle)!=identity['game_creation_native_utc_ticks']:raise c.ProbeFailure('postpatch_pid_creation_changed')
  image=api.image_path(handle)
  if c.common.ntpath.normcase(c.common.ntpath.normpath(image))!=c.common.ntpath.normcase(c.common.ntpath.normpath(str(pe.path))):raise c.ProbeFailure('path_identity')
  base=api.main_module(handle,image);s=Session(api,handle,r)
  if c.playerloc.parse_pe_header(s.read(base,4096))['page_sha256']!=c.common.EXPECTED_HEADER_SHA:raise c.ProbeFailure('header_identity')
  r['live_code_anchors']=verify_live_anchors(s,base,plan)
  ctx=w.inspect_current(s,base,pe,a.EXPECTED_ENTITY)
  r['context']=inspect_context(s,ctx);r['process_creation_utc_ticks']=identity['game_creation_native_utc_ticks'];r['cim_creation_utc_ticks']=identity['game_creation_utc_ticks'];r['status']=SUCCESS
 except c.ProbeFailure as e:r.update(status='stopped_on_failure',failed_operation=e.operation,win32_error=e.code,error_detail=e.detail)
 except Exception as e:r.update(status='unexpected_error_no_retry',error_type=type(e).__name__,error_detail=str(e))
 finally:
  if handle is not None:
   try:api.close(handle);r['handle_closed']=True
   except Exception as e:r.update(status='stopped_on_failure',handle_close_error=str(e))
 return r

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--pid',type=int,required=True);ap.add_argument('--game-root',required=True);ap.add_argument('--out',type=Path,required=True);args=ap.parse_args()
 plan=load_plan();identity=json.loads(IDENTITY.read_text('utf-8-sig'));method.verify_evidence();method.verified_getter_spec()
 pe=c.common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe')
 result=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:collect(pid,root,pe,identity,plan))
 result['scope']='Own debug privilege disabled, one bounded postpatch identity/layout validation; no combat payload or UI/RPC/game function calls.'
 with args.out.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
 print(json.dumps({'status':result['status'],'handle_closed':(result.get('game_probe') or {}).get('handle_closed')},ensure_ascii=False))
 return 0 if result['status']==SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
