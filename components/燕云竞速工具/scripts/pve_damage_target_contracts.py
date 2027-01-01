"""Offline receiver-register contracts. No process access or game calls.
A verified recipient is not proof of settled damage, full coverage, or a boss.
"""
import hashlib,json
import verify_pve_upstream_sync_retention as upstream

CONTRACTS={
 'client_sync':dict(index=2,entity_register=5,requested_eid_register=None,
  anchors={0:('SELF',5,0,0,1),1:('CALL',5,2,2,0),70:('SELF',7,5,16,1),74:('CALL',7,5,1,0)},
  constants={0:'get_local_entity',16:'push_sync_event'}),
 'client_sync_by_eid':dict(index=6,entity_register=6,requested_eid_register=1,
  anchors={9:('SELF',6,6,2,1),10:('MOVE',8,1,0,0),11:('CALL',6,3,2,0),25:('SELF',7,6,5,1),29:('CALL',7,5,1,0)},
  constants={0:'get_local_entity',1:'space',2:'get_entity',5:'push_sync_event'})}

def verify_one(method,spec,mapping):
 c=CONTRACTS[method]
 for i,v in c['constants'].items():
  if spec['constants'][i]!=v:raise ValueError('target_contract_constant')
 for pc,expected in c['anchors'].items():
  w=spec['code'][pc]
  actual=(mapping.get(str(w&127)),(w>>7)&255,(w>>16)&255,(w>>24)&255,(w>>15)&1)
  if actual!=expected:raise ValueError('target_contract_register_instruction')
 return dict(status='static_receiver_register_verified_not_live_target',entity_register=c['entity_register'],
  requested_eid_register=c['requested_eid_register'],id_field='id',
  identity_access='instance_owned_field_only_no_getter',game_function_called=False,
  damage_target_semantics_verified=False)

def verify():
 proof=upstream.verify()
 if not proof['passed']:raise ValueError('target_upstream_full_body_contract')
 raw=upstream.SOURCE.read_bytes(); root=json.loads(raw)['chunk']; mapping=upstream.scoped_map()
 routes={name:verify_one(name,root['protos'][c['index']],mapping) for name,c in CONTRACTS.items()}
 return dict(passed=True,source_sha256=hashlib.sha256(raw).hexdigest(),routes=routes,
  live_target_observed=False,game_process_access=False,complete_logging_verified=False)
