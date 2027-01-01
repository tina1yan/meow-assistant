"""Bounded metadata-only receiver binding for the existing unpack interceptor.
Never invokes game methods, scans memory, installs hooks, or accepts shape as identity.
"""
from pathlib import Path
import hashlib,json,struct,math
import probe_readonly_own_skill_metadata as own
import pve_prototype_readiness as readiness
import verify_pve_upstream_sync_retention as upstream
import verify_pve_behit_positional_contract as positional
import pve_damage_event_contracts as event_contracts
import pve_damage_target_contracts as target_contracts
ROOT=Path(__file__).resolve().parents[1]
BASE=positional.BASE
LAYOUT_FILE=ROOT/'logs_research/pve_method_layout_0356083817_20261024_once/probe_result.json'
LAYOUT_SHA='ca4c4b0e33a5ea141e2d31f7eae34f694536e110ad1ae2d5eea1f127cb909296'
FRAME_CHECKS={
 'verified_call_dispatch':{
 '0x4ec24e5':('mov','rax, qword ptr [rbx + 0x28]'),
 '0x4ec251c':('mov','qword ptr [rdi], rsi'),
 '0x4ec27de':('mov','qword ptr [r8], rsi'),
 '0x4ec27d6':('mov','qword ptr [r8 + 0x20], rdx')},
 'verified_vm_closure_context':{
 '0x4ece000':('mov','rax, qword ptr [r15]'),
 '0x4ece006':('mov','rbx, qword ptr [rax]'),
 '0x4ece00e':('mov','rdx, qword ptr [rbx + 0x20]')}}
# Same saved live-verified dispatcher establishes these pointer/offset uses.
# Previous link is corroborated separately by the exact saved unwind routine.
UNWIND_FILE=ROOT/'logs_research/pve_lua_call_layout_0356083817_20261024_once/probe_result.json'
UNWIND_SHA='3027335c85a6fa224b1c8d5aa299ed0fd4adeb111b77e954eb791375e0d204f0'
UNWIND_CHECKS={
 '0x4ec2d13':('mov','rbx, qword ptr [rsi + 0x10]'),
 '0x4ec2d27':('mov','rax, qword ptr [rbx]'),
 '0x4ec2d47':('mov','rax, qword ptr [rbx + 0x20]')}
ROUTES=(('client_sync',2,1,((9,'args',2),(39,'kwargs',3))),
        ('client_sync_by_eid',6,2,((17,'args',3),(23,'kwargs',4))),
        ('client_sync_local',5,1,((2,'args',2),(20,'kwargs',3))))

def verify_frame_evidence():
 raw=LAYOUT_FILE.read_bytes()
 if hashlib.sha256(raw).hexdigest()!=LAYOUT_SHA:raise ValueError('receiver_frame_evidence_hash')
 game=json.loads(raw)['game_probe'];anchors=[]
 if game.get('handle_closed') is not True:raise ValueError('receiver_frame_open_evidence')
 for label,checks in FRAME_CHECKS.items():
  sample=next(x for x in game['samples'] if x['label']==label)
  ins={x['rva']:(x['mnemonic'],x['operands']) for x in sample['analysis']['instructions']}
  if any(ins.get(a)!=v for a,v in checks.items()):raise ValueError('receiver_frame_instruction')
  anchors.append(dict(rva=int(sample['rva'],16),size=sample['bytes'],sha256=sample['sha256']))
 raw=UNWIND_FILE.read_bytes()
 if hashlib.sha256(raw).hexdigest()!=UNWIND_SHA:raise ValueError('receiver_unwind_evidence_hash')
 g=json.loads(raw)['game_probe']
 if g.get('handle_closed') is not True:raise ValueError('receiver_unwind_open_evidence')
 ins={x['rva']:(x['mnemonic'],x['operands']) for s in g['samples'] for x in s.get('analysis',{}).get('instructions',[])}
 if any(ins.get(a)!=v for a,v in UNWIND_CHECKS.items()):raise ValueError('receiver_unwind_instruction')
 # Every saved native layout used by frame walking must also match live code.
 for sample in g['samples']:
  addresses={x['rva'] for x in sample.get('analysis',{}).get('instructions',[])}
  if addresses.intersection(UNWIND_CHECKS):
   anchors.append(dict(rva=int(sample['rva'],16),size=sample['bytes'],sha256=sample['sha256']))
 return anchors

def load_specs():
 if not upstream.verify()['passed'] or not positional.verify()['passed']:raise ValueError('receiver_static_contract')
 root=json.loads(upstream.SOURCE.read_text(encoding='utf-8'))['chunk'];out=[]
 for name,index,event_reg,sites in ROUTES:
  spec=root['protos'][index]
  for pc,kind,reg in sites:
   if upstream.scoped_map().get(str(spec['code'][pc]&127))!='CALL':raise ValueError('receiver_not_callsite')
  out.append(dict(method=name,spec=spec,event_register=event_reg,sites=[dict(call_pc=pc,payload_kind=kind,input_register=reg) for pc,kind,reg in sites]))
 return out

def verify_body(s,value,spec):
 if value.get('tag')!=0x46:raise own.c.ProbeFailure('receiver_method_not_lua')
 addr=int(value['pointer'],16);cb=s.read(addr,40)
 if cb[8]!=6:raise own.c.ProbeFailure('receiver_closure_tag')
 proto=int.from_bytes(cb[32:40],'little');pb=s.read(proto,72)
 meta=readiness.require_materialized(pb)
 if s.string(int.from_bytes(pb[64:72],'little'))!=spec['source']:raise own.c.ProbeFailure('receiver_source_mismatch')
 mh=s.read(meta,32);cp=int.from_bytes(mh[24:32],'little');kp=int.from_bytes(mh[16:24],'little')
 expected=struct.pack('<'+'I'*len(spec['code']),*spec['code']);actual=s.read(cp,len(expected))
 if actual!=expected:raise own.c.ProbeFailure('receiver_body_mismatch')
 for i,v in enumerate(spec['constants']):
  got=own.w.scalar(s,own.c.lua.value(s.read(kp+i*16,16)))
  if type(got)!=type(v) or got!=v:raise own.c.ProbeFailure('receiver_constants_mismatch')
 if s.read(addr,40)!=cb or s.read(proto,72)!=pb or s.read(meta,32)!=mh or s.read(cp,len(expected))!=actual:raise own.c.ProbeFailure('receiver_body_changed')
 return dict(prototype=hex(proto),code_pointer=hex(cp),code_sha256=hashlib.sha256(actual).hexdigest(),word_count=len(spec['code']),exact_body_verified=True)

EVENT_SOURCE=BASE/'static/sync_handler/hexm__common__consts__sync_consts.json'
EVENT_SOURCE_SHA='4923176fcc4b15e7a80a9ca8ae5fd5d6192df650b0c06891cf2a436371c99fa3'

def verify_event_storage_evidence():
 raw=EVENT_SOURCE.read_bytes()
 if hashlib.sha256(raw).hexdigest()!=EVENT_SOURCE_SHA:raise ValueError('receiver_event_storage_evidence_hash')
 root=json.loads(raw)['chunk'];word=root['code'][53]
 if root['constants'][42]!='_sync_name_table' or word!=0x052a0198 or upstream.scoped_map().get(str(word&127))!='SETFIELD':raise ValueError('receiver_event_storage_contract')
 return dict(class_name='SyncEventTable',field='_sync_name_table',class_owned_default=True,source_sha256=EVENT_SOURCE_SHA)

def event_name_table(s,event,seed):
 # Ordinary property lookup checks own instance fields only. The source stores
 # this default on SyncEventTable itself. Read that exact class field; never
 # execute __index, invoke methods, enumerate classes, or follow guessed parents.
 evidence=verify_event_storage_evidence()
 names=own.a.optional(s,event,'_sync_name_table',seed)
 if own.a.exists(names):return names,dict(storage='instance',**evidence)
 if event.get('tag')!=0x4c:raise own.c.ProbeFailure('receiver_event_instance_type',detail=json.dumps({'type':event.get('type'),'tag':event.get('tag')}))
 address=int(event['pointer'],16);obj=s.read(address,48)
 if obj[8]!=12 or obj[24]!=0x4b or obj[40]!=0x5a:raise own.c.ProbeFailure('receiver_event_instance_layout')
 klass=int.from_bytes(obj[16:24],'little');header=s.read(klass,72)
 if header[8]!=11 or header[64]!=0x5a:raise own.c.ProbeFailure('receiver_event_class_layout')
 name=own.w.scalar(s,own.c.lua.value(header[24:40]))
 if name!=evidence['class_name']:raise own.c.ProbeFailure('receiver_event_class_identity',detail=json.dumps({'observed_class':name}))
 names=s.map_lookup(int.from_bytes(header[56:64],'little'),'_sync_name_table',seed,gc_tag=26)
 if s.read(address,48)!=obj or s.read(klass,72)!=header:raise own.c.ProbeFailure('receiver_event_class_changed')
 return names,dict(storage='exact_instance_class_default',**evidence)

def resolve_event_identities(s,event,seed):
 proof=event_contracts.verify();names,storage=event_name_table(s,event,seed);out=[];records=[]
 for expected in proof['schemas'].values():
  record=own.a.optional(s,names,expected['sync_name'],seed)
  # Missing optional presentation diagnostics must not disable received hits.
  if expected.get('diagnostic_only') is True and record.get('type') in ('nil','missing'):continue
  observed={key:own.w.scalar(s,own.a.optional(s,record,key,seed)) for key in ('sync_id','sync_name','func_name','module_name','cls_name')}
  if type(observed['sync_id']) is not int or observed['sync_id']<=0 or any(observed[key]!=expected[key] for key in ('sync_name','func_name','module_name','cls_name')):
   if expected.get('diagnostic_only') is True:continue
   raise own.c.ProbeFailure('receiver_damage_event_identity',detail=json.dumps(observed,ensure_ascii=False))
  if expected.get('diagnostic_only') is True and any(x['event_id']==observed['sync_id'] for x in out):continue
  records.append((expected['sync_name'],record,observed['sync_id'],expected.get('diagnostic_only') is True))
  out.append(dict(event_id=observed['sync_id'],event_name=expected['sync_name'],positional_fields=expected['positional_fields'],**({'diagnostic_only':True} if expected.get('diagnostic_only') is True else {})))
 if len({row['event_id'] for row in out})!=len(out):raise own.c.ProbeFailure('receiver_event_id_collision')
 rebound,_=event_name_table(s,event,seed)
 if rebound!=names:raise own.c.ProbeFailure('receiver_event_table_changed')
 for name,record,event_id,optional in records:
  if own.a.optional(s,names,name,seed)!=record or own.w.scalar(s,own.a.optional(s,record,'sync_id',seed))!=event_id:
   if optional:
    out=[row for row in out if row['event_name']!=name]
    continue
   raise own.c.ProbeFailure('receiver_event_record_changed')
 return out,storage

def pending_body(s,value,spec):
 """Pin only the currently bound closure/prototype, never unready metadata.

 Full source/code/constants verification is deferred to this exact closure's
 natural callback on the existing decode hook. Unverified routes emit no data.
 """
 if value.get('tag')!=0x46:raise own.c.ProbeFailure('receiver_method_not_lua')
 addr=int(value['pointer'],16);cb=s.read(addr,40)
 if cb[8]!=6:raise own.c.ProbeFailure('receiver_closure_tag')
 proto=int.from_bytes(cb[32:40],'little');pb=s.read(proto,72)
 state=readiness.metadata_state(pb)
 if state['metadata_pointer_available']:raise own.c.ProbeFailure('receiver_pending_state_changed')
 source=spec.get('source');words=spec.get('code');constants=spec.get('constants')
 if (not isinstance(source,str) or not source.isascii() or len(source)>256
     or not isinstance(words,list) or not 1<=len(words)<=128
     or any(type(w) is not int or not 0<=w<=0xffffffff for w in words)
     or not isinstance(constants,list) or len(constants)>32
     or any(v is not None and type(v) not in (bool,int,float,str) for v in constants)
     or any(isinstance(v,str) and (not v.isascii() or len(v)>256) for v in constants)
     or any(type(v) in (int,float) and (not math.isfinite(v) or abs(v)>9007199254740991) for v in constants)):
  raise own.c.ProbeFailure('receiver_pending_contract_bound')
 if s.read(addr,40)!=cb or s.read(proto,72)!=pb:raise own.c.ProbeFailure('receiver_body_changed')
 return dict(prototype=hex(proto),closure=hex(addr),code_pointer=None,
             word_count=len(words),exact_body_verified=False,
             verification_state='pending_natural_callback',
             expected_source=source,expected_code=words,expected_constants=constants,
             expected_constant_types=[('nil' if v is None else {bool:'boolean',int:'integer',float:'number',str:'string'}[type(v)]) for v in constants],
             game_function_called=False,followed_metadata_pointer=False)

def inspect(s,ctx,image_base,*,defer_unmaterialized=False):
 if type(defer_unmaterialized) is not bool:raise ValueError('receiver_deferred_flag')
 s.report['damage_preflight_stage']='receiver_engine_and_frames'
 anchors=verify_frame_evidence();readiness.verify_live_engine(s,image_base)
 for a in anchors:
  if hashlib.sha256(s.read(image_base+a['rva'],a['size'])).hexdigest()!=a['sha256']:raise own.c.ProbeFailure('receiver_live_frame_code')
 target_proof=target_contracts.verify()
 seed=ctx['seed'];loaded=own.a.optional(s,own.a.optional(s,{'type':'table','pointer':hex(ctx['globals'])},'package',seed),'loaded',seed)
 def field(obj,key):return own.a.optional(s,obj,key,seed)
 module=field(loaded,'hexm.client.entities.server.common_members.sync_base');klass=field(module,'SyncBase');routes=[];skipped=[]
 for row in load_specs():
  s.report['damage_preflight_stage']='receiver_method_body'
  s.report['damage_preflight_method']=row['method']
  method=field(klass,row['method'])
  try:body=verify_body(s,method,row['spec'])
  except own.c.ProbeFailure as exc:
   # This optional third route is never materialized/called by the tool. Absence
   # of its readable body must not disable the two already verified routes.
   if row['method']=='client_sync_local' and exc.operation=='prototype_metadata_unmaterialized':
    skipped.append(dict(method=row['method'],reason=exc.operation,followed_metadata_pointer=False,intercepted=False));continue
   if defer_unmaterialized and exc.operation=='prototype_metadata_unmaterialized' and row['method'] in ('client_sync','client_sync_by_eid'):
    body=pending_body(s,method,row['spec'])
   else:raise
  if field(klass,row['method'])!=method:raise own.c.ProbeFailure('receiver_method_binding_changed')
  routes.append(dict(method=row['method'],event_register=row['event_register'],sites=row['sites'],target_binding=target_proof['routes'].get(row['method']),**body))
 s.report['damage_preflight_stage']='receiver_event_identities'
 evmod=field(loaded,'hexm.common.consts.sync_consts');ev=field(evmod,'SyncEvent')
 events,storage=resolve_event_identities(s,ev,seed);event_id=next(row['event_id'] for row in events if row['event_name']=='Behit')
 s.report['damage_preflight_stage']='receiver_binding_complete'
 s.report.pop('damage_preflight_method',None)
 return dict(status='metadata_bound_not_live_frame_verified',deferred_body_verification=any(r.get('verification_state')=='pending_natural_callback' for r in routes),routes=routes,skipped_optional_routes=skipped,behit_event_id=event_id,max_frames=6,
  frame_offsets=dict(state_ci=0x28,func=0,previous=0x10,saved_pc=0x20),
  current_frame_verified=False,event_frame_observed=False,actual_damage_captured=False,
  named_event='Behit',event_schemas=events,event_storage=storage,game_function_called=False,positional_fields=positional.verify()['positional_fields'])
