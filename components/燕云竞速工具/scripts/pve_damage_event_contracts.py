"""Offline, hash-pinned receive-event schemas. No process access or game calls.
Schemas are candidate interpretation only: no lossless delivery/damage semantics claim.
"""
from pathlib import Path
import copy,hashlib,json
import verify_pve_behit_positional_contract as positional
BASE=positional.BASE
PINS={
 'consts':('static/sync_handler/hexm__common__consts__sync_consts.json','4923176fcc4b15e7a80a9ca8ae5fd5d6192df650b0c06891cf2a436371c99fa3'),
 'behit':('static/sync_queue/hexm__client__entities__local__sync__common__sync_behit.json','f9652d4e69d5ee76b40a226739196a6eca5ae697ea8fc4d2004e3c071bad647b'),
 'harmtext':('static/harmtext/hexm__client__entities__local__sync__common__sync_harmtext.json','6410bf97c074380de04d80519d5894ecc125821342814227e67f2431c6bdc553')}
EVENTS=(('Behit','behit','sync_behit.SyncBehit'),('BehitWithoutAnim','behit_without_anim','sync_behit.SyncBehit'),('HpHarmText','hp_harmtext','sync_harmtext.SyncHarmtext'))
HARM_REGISTER_SPAN=(200,[1023771426,2982915,3015811,3048707,168101265,17171282])
HARM_HYP=BASE/'harmtext_receiver_hypothesis.lua'
HARM_HYP_SHA='d6d491b4dc64fad4f5c1ef0ab6a878fdf77029f5427568ea506740fbed7bb788'
REGISTER_SPANS=((100,[1023771426,2196483,2229379,2262275,168101265,369427985,202048952,252446140,1174734353,202048952,252446140,2262531,17236818]),(153,[1023771426,2622467,2229379,2655491,168101265,369427985,202048952,252446140,17171282]),(212,[1023771426,3146755,3015811,3179779,168101265,17171282]))
HP_HYP=b"""return function(self, data)
 self._owner:_process_behit_num_tips(data, {jm_calc_type=1})
 local play_ef=data:get("effect")
 if play_ef then self._owner:play_effect(play_ef) end
end"""

def optional_harmtext_schema(roots):
 cs=roots['consts']['constants'];harm=roots['harmtext']
 start,words=HARM_REGISTER_SPAN
 if roots['consts']['code'][start:start+len(words)]!=words or cs[91:94]!=['HarmText','sync_harmtext.SyncHarmtext','harmtext']:raise ValueError('harmtext_registration')
 if harm['code'][26:34]!=[394240,361603,394499,427395,460291,17106002,1118,135201688] or harm['constants'][11:16]!=['harmtext_id','target_id','main_id','all_show','harmtext']:raise ValueError('harmtext_args_registration')
 raw=HARM_HYP.read_bytes()
 if hashlib.sha256(raw).hexdigest()!=HARM_HYP_SHA:raise ValueError('harmtext_hypothesis_hash')
 stock=positional.compile_only(raw)['protos'][0];mapping=positional.mapping();mapping['71']='EQ'
 if positional.compare_proto(stock,harm['protos'][0],mapping) or not positional.binding(harm,'main.0','harmtext',mapping):raise ValueError('harmtext_receiver_body')
 return dict(sync_name='HarmText',func_name='harmtext',module_name='sync_harmtext',cls_name='SyncHarmtext',positional_fields=['harmtext_id','target_id','main_id','all_show'],diagnostic_only=True)

def verify():
 roots={};sources=[]
 for name,(rel,sha) in PINS.items():
  p=BASE/rel;raw=p.read_bytes()
  if hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('event_contract_hash_'+name)
  roots[name]=json.loads(raw)['chunk'];sources.append(dict(path=str(p),sha256=sha))
 for start,words in REGISTER_SPANS:
  if roots['consts']['code'][start:start+len(words)]!=words:raise ValueError('event_registration_span')
 cs=roots['consts']['constants']
 if [cs[x] for x in (67,69,80,81,96,97)]!=['Behit','behit','BehitWithoutAnim','behit_without_anim','HpHarmText','hp_harmtext']:raise ValueError('event_registration_names')
 behit=roots['behit'];harm=roots['harmtext']
 if behit['code'][47:54]!=[525696,251987473,269256226,132690,16778706,132574,185861272] or [behit['constants'][x] for x in (15,16,20)]!=['BEHIT_ARGS','unpack','behit_without_anim']:raise ValueError('without_anim_schema_registration')
 if harm['code'][40:47]!=[394240,623747,656643,689539,17040466,66654,135660440] or [harm['constants'][x] for x in (19,20,21,22)]!=['damage','fromer_id','skill_id','hp_harmtext']:raise ValueError('hp_harm_schema_registration')
 # Only this known 17->16 word method omits table EXTRAARG; no generic relocation.
 stock=positional.compile_only(HP_HYP)['protos'][0];game=harm['protos'][2]
 if len(stock['code'])!=17 or len(game['code'])!=16 or positional.OPNAMES[stock['code'][4]&127]!='EXTRAARG':raise ValueError('hp_harm_extraarg_contract')
 adjusted=copy.deepcopy(stock);del adjusted['code'][4]
 issues=positional.compare_proto(adjusted,game,positional.mapping())
 if issues:raise ValueError('hp_harm_method_mismatch:'+json.dumps(issues))
 proof=positional.verify()
 if not proof['passed']:raise ValueError('base_behit_contract')
 schemas={name:dict(sync_name=name,func_name=func,module_name=klass.split('.')[0],cls_name=klass.split('.')[1],positional_fields=(['damage','fromer_id','skill_id'] if name=='HpHarmText' else proof['positional_fields'])) for name,func,klass in EVENTS}
 # This is a presentation route. Its fields are diagnostic evidence ONLY,
 # never another received hit or an independent contribution to damage totals.
 try:schemas['HarmText']=optional_harmtext_schema(roots)
 except (ValueError,FileNotFoundError):pass
 return dict(passed=True,schemas=schemas,source_evidence=sources,game_process_access=False,actual_damage_captured=False,full_coverage_verified=False,hp_harm_is_numeric_tip_path_not_independent_extra_damage=True,warning='Multiple presentation/received-hit paths may represent the same hit. Never sum or deduplicate without actual identity evidence.')
