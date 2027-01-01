"""Offline positional received-hit contract proof. Never loads game bytecode or attaches.
Compiler relocation rules apply only to the named, hash-pinned prototype.
"""
from pathlib import Path
import copy,hashlib,json,sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT)]
from inspect_grey_lua import OPNAMES
from verify_pve_combat_stat_schema import compile_only
from verify_pve_client_sync_source import compare_proto,binding
from verify_pve_upstream_sync_retention import scoped_map
BASE=ROOT/'logs_research/pve_realtime_skill_source_0356083817_20261025'
PINS={
 'combat_conf':('static/combat_conf/hexm__common__consts__combat_conf.json','f28321ea0f54c3bf74c3ab1ff9fb6c7bdb88e2c728db6548af3475e8501200e5'),
 'handler':('static/sync_handler/hexm__client__entities__local__sync__sync_handler.json','04b734cd8caede6e830215959babf6332c0d68bbcd6589c28650e78cd47f58cb'),
 'decorator':('static/sync_handler/hexm__common__consts__sync_consts.json','4923176fcc4b15e7a80a9ca8ae5fd5d6192df650b0c06891cf2a436371c99fa3'),
 'receiver':('static/sync_queue/hexm__client__entities__local__sync__common__sync_behit.json','f9652d4e69d5ee76b40a226739196a6eca5ae697ea8fc4d2004e3c071bad647b')}
BASE_FIELDS=('damage','hurt','fromer_id','skill_id','calcpoint_id','behit_anim','behit_yaw','shake_anim','strength','fromer_anim','behit_attach_mode','absorbed_heal','behit_duration')
EXTRA_FIELDS=('behit_param','flag','anim_variables','hit_info')
CONVERT_SOURCE=b"""return function(self, worker, method_name, args, kwargs)
 local keys=worker.ARGS
 if keys then
  keys=keys:get(method_name)
  if keys and args and #args>0 then
   for i,key in pairs(keys) do
    if i<=#args then
     local value=args[i]
     if value~=nil then kwargs[key]=value end
    else break end
   end
  end
 end
end"""
def mapping():
 m=scoped_map();m.update({'21':'SETTABLE','23':'SETFIELD','30':'NEWTABLE','66':'LEN','14':'GETTABLE','73':'LE','93':'SETLIST','95':'VARARG','78':'GTI'});return m

def compare_converter(stock,game):
 issues=[]
 if len(stock['code'])!=31 or len(game['code'])!=31:return [{'reason':'converter_word_count'}]
 if stock['stack']!=13 or game['stack']!=14:issues.append({'reason':'converter_iterator_stack'})
 adjusted=copy.deepcopy(stock);adjusted['stack']+=1
 # The custom five-state iterator adds one register only in its body.
 for pc,w in enumerate(adjusted['code']):
  if pc==16:
   if OPNAMES[w&127]!='CALL' or w>>24!=5:issues.append({'reason':'iterator_results'})
   w+=1<<24
  if pc in (18,19,21,22):w+=1<<7
  if pc in (19,24):w+=1<<16
  if pc in (21,24):w+=1<<24
  adjusted['code'][pc]=w
 return issues+compare_proto(adjusted,game,mapping())

def schema(root):
 m=mapping();code=root['code'];cs=root['constants']
 def op(pc,name,a=None,b=None,c=None,k=None):
  w=code[pc]
  if m.get(str(w&127))!=name or any(v is not None and v!=x for v,x in [(a,(w>>7)&255),(b,(w>>16)&255),(c,w>>24),(k,(w>>15)&1)]):raise ValueError('schema_instruction_'+str(pc))
  return w
 op(312,'NEWTABLE',a=12,c=13);op(313,'EXTRAARG',a=0,b=0,c=0)
 values=[]
 for i in range(13):
  w=op(314+i,'LOADK',a=13+i);values.append(cs[w>>15])
 if tuple(values)!=BASE_FIELDS:raise ValueError('base_field_order')
 op(327,'SETLIST',a=12,b=13,c=0,k=0)
 op(361,'SELF',a=15,b=12,k=1)
 if cs[code[361]>>24]!='copy':raise ValueError('base_schema_copy')
 op(362,'CALL',a=15,b=2,c=2);op(363,'SETFIELD',a=0,c=15,k=0)
 if cs[(code[363]>>16)&255]!='BEHIT_ARGS':raise ValueError('schema_export')
 op(364,'GETFIELD',a=15,b=0)
 if cs[code[364]>>24]!='BEHIT_ARGS':raise ValueError('schema_extension_target')
 op(365,'SELF',a=15,b=15,k=1)
 if cs[code[365]>>24]!='extend':raise ValueError('schema_extension')
 op(366,'NEWTABLE',a=17,c=4);op(367,'EXTRAARG',a=0,b=0,c=0)
 extra=[]
 for i in range(4):extra.append(cs[op(368+i,'LOADK',a=18+i)>>15])
 if tuple(extra)!=EXTRA_FIELDS:raise ValueError('extra_field_order')
 op(372,'SETLIST',a=17,b=4,c=0,k=0);op(373,'CALL',a=15,b=3,c=1)
 return values+extra

def verify():
 roots={};sources=[]
 for name,(rel,sha) in PINS.items():
  path=BASE/rel;raw=path.read_bytes()
  if hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('evidence_hash_'+name)
  roots[name]=json.loads(raw)['chunk'];sources.append({'path':str(path),'sha256':sha})
 fields=schema(roots['combat_conf']);handler=roots['handler'];stock=compile_only(CONVERT_SOURCE)['protos'][0]
 issues=compare_converter(stock,handler['protos'][9])
 if not binding(handler,'main.9','_convert_sync_args',mapping()):issues.append({'reason':'converter_method_binding'})
 # A fixed, already hash-validated registration sequence: sync_method(*BEHIT_ARGS), closure, .behit.
 recv=roots['receiver'];cs=recv['constants'];words=recv['code']
 expected=[(31,'MOVE',10,8,0),(32,'GETFIELD',11,5,15),(33,'SELF',11,11,16),(34,'CALL',11,2,0),(35,'CALL',10,0,1),(36,'CLOSURE',10,0,0),(37,'SETFIELD',9,17,10)]
 for pc,name,a,bb,c in expected:
  w=words[pc]
  if mapping().get(str(w&127))!=name or ((w>>7)&255,(w>>16)&255,w>>24)!=(a,bb,c):issues.append({'reason':'receiver_registration','pc':pc})
 if cs[15]!='BEHIT_ARGS' or cs[17]!='behit':issues.append({'reason':'receiver_registration_names'})
 # Hash-pinned decorator establishes ARGS[function]=argument list, not a guessed wire event id.
 dec=roots['decorator']['protos'][0]['protos'][0]
 if dec['constants']!=['ARGS'] or len(dec['code'])!=10:issues.append({'reason':'decorator_contract'})
 if dec['code'][7]>>7 != ((3<<7)|(2<<16)|(4<<24))>>7 or mapping().get(str(dec['code'][7]&127))!='SETTABLE':issues.append({'reason':'decorator_args_binding'})
 return dict(passed=not issues,issues=issues,positional_fields=fields,field_count=len(fields),source_evidence=sources,
  evidence_scope='Offline schema and exact argument-conversion method. Not proof that a sampled decode was a received hit.',
  game_process_access=False,game_bytecode_executed=False,actual_damage_captured=False,team_damage_verified=False,
  cause_of_previous_empty_capture_proven=False,event_identity_at_decoder_verified=False,
  warning='Shape-only matching is unverified: positional scalars require proven event/worker identity before use as damage.')
if __name__=='__main__':
 result=verify();out=BASE/'behit_positional_contract_proof.json';out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False));raise SystemExit(0 if result['passed'] else 2)
