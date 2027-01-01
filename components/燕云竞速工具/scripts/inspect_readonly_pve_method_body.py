"""Read only the exact named runtime getter body; never execute it."""
from pathlib import Path
import sys,json,hashlib,struct
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_readonly_pve_live_paths as live
from yylogs.runtime_paths import evidence_path
c=live.c;a=live.a;w=live.w
ROOT=Path(__file__).resolve().parents[1]
CONTRACT=ROOT/'logs_research/pve_method_contract_0356083817_20261024/contract.json'

def verify_evidence():
 spec=json.loads(CONTRACT.read_text('utf-8'))
 for row in spec['evidence']:
  p=evidence_path(row['path'],ROOT);raw=p.read_bytes()
  if hashlib.sha256(raw).hexdigest()!=row['sha256']:raise c.ProbeFailure('method_body_evidence_hash')
  g=json.loads(raw)['game_probe']
  if not g['handle_closed']:raise c.ProbeFailure('method_body_evidence_handle')
  sample=next(x for x in g['samples'] if x['label']==row['sample']);ins={x['rva']:x for x in sample['analysis']['instructions']}
  for addr,expected in row['checks'].items():
   item=ins[addr]
   if [item['mnemonic'],item['operands']]!=expected:raise c.ProbeFailure('method_body_offset_evidence')
 return spec

def verified_getter_spec():
 # The count is from the exact full static method, NEVER metadata +0x0c.
 proof=json.loads((ROOT/'logs_research/pve_engine_space_event_0356083817_20261024/getter_verification.json').read_text('utf-8'))
 if not proof.get('passed') or proof.get('operand_issues') or proof.get('method_binding')!=['get_engine_space_data']:
  raise c.ProbeFailure('method_body_static_verification')
 for key in ('static','runtime'):
  if hashlib.sha256(evidence_path(proof[key+'_file'],ROOT).read_bytes()).hexdigest()!=proof[key+'_sha256']:
   raise c.ProbeFailure('method_body_static_evidence_hash')
 root=json.loads(evidence_path(proof['static_file'],ROOT).read_text('utf-8'))['chunk']
 getter=next(x for x in root['protos'] if x['path']=='main.2')
 if getter['code']!=proof['exact_static_code'] or getter['constants']!=proof['constants']:
  raise c.ProbeFailure('method_body_static_contract')
 return {'source':getter['source'],'words':getter['code'],'constants':getter['constants']}

def read_body(s,method):
 if method.get('tag')!=0x46:return {'status':'not_lua_closure_not_expanded','method':method}
 spec=verified_getter_spec();count=len(spec['words'])
 if not 1<=count<=64:raise c.ProbeFailure('method_body_static_code_bound')
 ptr=int(method['pointer'],16);cb=s.read(ptr,40)
 if cb[8]!=6:raise c.ProbeFailure('method_body_closure_gc')
 prototype=int.from_bytes(cb[32:40],'little');pb=s.read(prototype,72)
 if pb[8]!=0x0e:raise c.ProbeFailure('method_body_prototype_gc')
 source_ptr=int.from_bytes(pb[64:72],'little');source=s.string(source_ptr) if source_ptr else None
 if source!=spec['source']:raise c.ProbeFailure('method_body_source_mismatch')
 meta=int.from_bytes(pb[48:56],'little');header=s.read(meta,32)
 codeptr=int.from_bytes(header[24:32],'little');kptr=int.from_bytes(header[16:24],'little');raw=s.read(codeptr,count*4)
 words=list(struct.unpack('<'+'I'*count,raw))
 if words!=spec['words']:raise c.ProbeFailure('method_body_code_mismatch')
 constants={}
 for i,expected in enumerate(spec['constants']):
  value=c.lua.value(s.read(kptr+i*16,16));scalar=w.scalar(s,value)
  if type(scalar)!=type(expected) or scalar!=expected:raise c.ProbeFailure('method_body_constant_mismatch')
  constants[str(i)]={'type':value,'scalar':scalar}
 if s.read(ptr,40)!=cb or s.read(prototype,72)!=pb or s.read(meta,32)!=header:raise c.ProbeFailure('method_body_changed_during_read')
 return {'status':'exact_static_verified_body_read_not_executed','source':source,'code_count':count,'code_count_source':'exact compiler-verified static method','metadata_0x0c_interpreted_as_count':False,'code_sha256':hashlib.sha256(raw).hexdigest(),'prototype_gc_tag':pb[8],'instructions':[{'pc':i,'word':word} for i,word in enumerate(words)],'constants':constants,'game_function_called':False,'runtime_damage_schema_verified':False}

def inspect(s,ctx):
 verify_evidence();seed=ctx['seed'];space=a.optional(s,ctx['game_globals'],'space',seed);sid=w.scalar(s,a.optional(s,space,'dungeon_sid',seed))
 result={'dungeon_sid':sid,'account':'0356083817','scope':'matching own avatar exact named method metadata/body only; no other players or combat payload'}
 meta=live.read_engine_space_getter_metadata(s,ctx['server_player'],seed);result['getter_metadata']=meta
 if meta['status']=='method_metadata_only':result['getter_body']=read_body(s,meta['chain'][-1]['method_type'])
 return result

if __name__=='__main__':
 verify_evidence();live.inspect_context=inspect
 raise SystemExit(live.main())
