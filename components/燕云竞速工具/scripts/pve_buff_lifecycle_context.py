"""Fresh, bounded identity/code/recipient preflight; no Hook or game calls."""
import hashlib,json
from pathlib import Path
import probe_readonly_buff_dispatcher_helpers as helpers
import pve_buff_native_fields as fields
import pve_buff_training_scope as training
import pve_damage_receiver_identity as receiver
from verify_buff_receive_contract import PINS,verify
m=helpers.m
ROOT=Path(__file__).resolve().parents[1]
CODE_PINS=((0x20b3300,512,"70307a48b4c9e7b88d6205f7fb97426e5d38f62187fa735938ea660def63f693"),
 (0x2ff2aa0,1024,"170b1082e41594244df59e1599b5768d3280947ba554f2f8dc83959067e0375c"))
ACTIONS=("E_DATA_ACTION_INSERT","E_DATA_ACTION_DELETE","E_DATA_ACTION_MODIFY","E_DATA_ACTION_UPDATE")
EVENT_EVIDENCE=ROOT/"logs_research/rdps_buff_hook_route_20261026/event_action_static/hexm__client__consts__event_consts.json"
EVENT_EVIDENCE_SHA="d2d596115a1afb64366ec07837d13dec0cdedd01407c4458cd1fe7d3b007708e"
EVENT_EXPORT_WORDS=[131741, 97, 257098499, 33948309, 257131267, 67502741, 777, 257033091, 117834510, 328576, 66589, 97, 257066115, 66910, 168363029, 16974674, 16941780, 16876372]

def verify_event_exports():
 raw=EVENT_EVIDENCE.read_bytes()
 if hashlib.sha256(raw).hexdigest()!=EVENT_EVIDENCE_SHA:raise ValueError("buff_event_exports_source_changed")
 root=json.loads(raw)["chunk"]
 if root["constants"][-4:]!=["setmetatable","__index","DECLARED_EVENTS","lazy_event"] or root["code"][31310:31328]!=EVENT_EXPORT_WORDS:
  raise ValueError("buff_event_declared_export_changed")
 return True

def prepare_display_context(s,ctx,pe,decoder,result,*,observe_self_state=False):
 # Optional notification-only diagnostic. Never treat display status as damage
 # attribution or fabricate application/removal from its incomplete payload.
 import verify_buff_only_show_contract as proof
 if not proof.verify()["passed"]:raise m.c.ProbeFailure("display_static_contract_changed")
 seed=ctx["seed"];scope=result["callback_diagnostic_context"]
 dispatcher=m.a.optional(s,ctx["game_globals"],"gui_data_dispatcher",seed)
 if dispatcher.get("tag")!=0x4c:raise m.c.ProbeFailure("display_dispatcher_instance_required")
 address=int(dispatcher["pointer"],16);head=s.read(address,48)
 if head[8]!=12 or head[24]!=0x4b or head[40]!=0x5a:raise m.c.ProbeFailure("display_dispatcher_layout")
 klass={"tag":0x4b,"type":"custom_class","pointer":hex(int.from_bytes(head[16:24],"little"))}
 base=s.api.main_module(s.handle,str(pe.path))
 method=m.inspect_method(s,klass,seed,base,pe,decoder)
 sample=method.get("code_sample") or {}
 original=result["classes"]["native_dispatcher"]["code_sample"]
 if sample.get("rva")!=original["rva"] or sample.get("sha256")!=original["sha256"]:
  raise m.c.ProbeFailure("display_dispatcher_native_entry_unverified")
 path=("package","loaded","hexm.client.entities.local.common_members.buff_base","BuffBase","add_only_show_buff")
 value,_=m.t.raw_path(s,ctx["globals"],path,seed)
 root=json.loads(PINS["local_buff_base"][0].read_text("utf8"))["chunk"]
 spec=next(p for p in root["protos"] if p["path"]=="main.51")
 try:
  body=receiver.verify_body(s,value,spec)
 except m.c.ProbeFailure as exc:
  if exc.operation!='prototype_metadata_unmaterialized':raise
  # An optional display writer may never have run in this process. Do not
  # materialize it, accept its unverified body, or block verified native Buffs.
  # Disable this route and all GUI state reads for this capture instead.
  body={"exact_body_verified":False,"status":"unavailable_unmaterialized_not_followed",
        "reason":exc.operation,"game_function_called":False}
 after,_=m.t.raw_path(s,ctx["globals"],path,seed)
 if after!=value or s.read(address,48)!=head or m.a.optional(s,ctx["game_globals"],"gui_data_dispatcher",seed)!=dispatcher:
  raise m.c.ProbeFailure("display_binding_changed")
 display_ready=body.get("exact_body_verified") is True
 if display_ready:scope["display_observation"]={"enabled":True,"dispatcher":dispatcher["pointer"],"event_name":"Buff-"+ctx["entity_id"],"target_entity_id":ctx["entity_id"],"mode":"notification_only_not_lifecycle"}
 if observe_self_state:
  actor=m.a.optional(s,ctx["game_globals"],"main_player",seed)
  if actor!=ctx["player"] or actor.get("tag")!=0x4c or m.w.scalar(s,m.a.optional(s,actor,"id",seed))!=ctx["entity_id"]:
   raise m.c.ProbeFailure("self_state_current_actor_unverified")
  scope["self_state_observation"]={"enabled":True,"actor":actor["pointer"],"target_entity_id":ctx["entity_id"],"initial_baseline_on_verified_realm_callback":True,"display_state_enabled":display_ready,"display_unavailable_reason":None if display_ready else "prototype_metadata_unmaterialized"}
  if display_ready:scope["display_observation"]["mode"]="notification_and_bounded_current_self_state_not_complete_lifecycle"
 result["lifecycle_preflight"]["display_preflight"]={"native_method":method,"add_only_show_body":body,"source_identity_verified":False,"lifecycle_ready":False,"available":display_ready,"unavailable_reason":None if display_ready else "prototype_metadata_unmaterialized","native_buff_channel_preserved":True}

def inspect_context(s,ctx,pe,decoder,*,require_pve=True,training_scope=None,observe_display_status=False,observe_self_state=False):
 if type(observe_self_state) is not bool or observe_self_state and not observe_display_status:raise ValueError("self_state_requires_display_opt_in")
 if type(observe_display_status) is not bool:raise ValueError("display_observation_flag")
 if training_scope is not None:training.validate(training_scope)
 if not verify()["passed"]:raise m.c.ProbeFailure("buff_contract_changed")
 verify_event_exports()
 result=helpers.inspect_context(s,ctx,pe,decoder)
 scope=result["callback_diagnostic_context"]
 result["lifecycle_preflight"]={"ready":False,"actual_buff_events_captured":False}
 live=result["lifecycle_preflight"]
 base=s.api.main_module(s.handle,str(pe.path));seed=ctx["seed"]
 live["code_pins"]=[]
 sample=result["classes"]["native_dispatcher"]["code_sample"]
 for sample in [sample]+result["direct_helper_samples"]:
  live["code_pins"].append({"rva":int(sample["rva"],16),"hex":sample["code_hex"]})
 for rva,size,pin in CODE_PINS:
  raw=s.read(base+rva,size)
  if hashlib.sha256(raw).hexdigest()!=pin:raise m.c.ProbeFailure("buff_native_code_changed")
  live["code_pins"].append({"rva":rva,"hex":raw.hex()})
 live["method_bodies"]=[]
 for label,module,klass,path,method in (
  ("buff_base","hexm.client.entities.server.common_members.buff_base","BuffBase","main.3","_handle_buff_data_event"),
  ("setattr","hexm.client.entities.server.common_members.setattr_base","SetattrBase","main.7","_real_dispatch_data_event")):
  value,trail=m.t.raw_path(s,ctx["globals"],("package","loaded",module,klass,method),seed)
  root=json.loads(PINS[label][0].read_text("utf8"))["chunk"]
  spec=next(p for p in root["protos"] if p["path"]==path)
  body=receiver.verify_body(s,value,spec)
  live["method_bodies"].append({"method":method,**body})
  after,_=m.t.raw_path(s,ctx["globals"],("package","loaded",module,klass,method),seed)
  if after!=value:raise m.c.ProbeFailure("buff_runtime_binding_changed")
 # Verify the current build's native field path on one already-present own
 # Buff before any event Hook may arm. No recipient or source is inferred.
 bag=m.a.optional(s,ctx["player"],"_buffs",seed)
 items=m.a.buff_objects(s,bag,max_items=256,max_log_nodes=9)
 if not items:raise m.c.ProbeFailure("buff_no_own_sample_native_path_unverified")
 key,obj=items[0]
 if m.w.scalar(s,m.a.optional(s,obj,"owner_id",seed))!=ctx["entity_id"]:
  raise m.c.ProbeFailure("buff_preflight_sample_owner")
 payload=m.a.optional(s,obj,"_server_buff",seed)
 live["own_native_sample"]=fields.read_fields(s,payload,seed,base,pe,recipient_verified=True)
 action_values=[]
 live["action_resolution"]=[]
 for name in ACTIONS:
  value,trail=m.t.raw_path(s,ctx["globals"],("package","loaded","hexm.client.consts.event_consts","DECLARED_EVENTS",name),seed)
  live["action_resolution"].append({"name":name,"trail":trail,"value_type":value.get("type"),"value_tag":value.get("tag")})
  scalar=m.w.scalar(s,value)
  if type(scalar) is not int:raise m.c.ProbeFailure("buff_action_constant_unsupported",detail=name)
  action_values.append({"name":name.removeprefix("E_DATA_ACTION_").lower(),"id":scalar})
 if len(set(v["id"] for v in action_values))!=4:raise m.c.ProbeFailure("buff_action_collision")
 live["actions"]=action_values
 # Re-read IDs and recipient/scene references after native field/code reads.
 for row,name in zip(action_values,ACTIONS):
  value,_=m.t.raw_path(s,ctx["globals"],("package","loaded","hexm.client.consts.event_consts","DECLARED_EVENTS",name),seed)
  if type(m.w.scalar(s,value)) is not int or m.w.scalar(s,value)!=row["id"]:
   raise m.c.ProbeFailure("buff_action_changed_during_preflight")
 if m.a.optional(s,ctx["server_player"],"data_dispatcher",seed)!=scope["server_dispatcher"]:
  raise m.c.ProbeFailure("buff_recipient_changed_during_preflight")
 space=m.a.optional(s,ctx["game_globals"],"space",seed)
 if m.w.scalar(s,m.a.optional(s,space,"_space_id",seed))!=scope["scene_id"] or m.w.scalar(s,m.a.optional(s,space,"dungeon_sid",seed))!=scope["dungeon_sid"]:
  raise m.c.ProbeFailure("buff_scene_changed_during_preflight")
 own_dispatcher=scope["server_dispatcher"]
 if own_dispatcher.get("tag")!=0x4c:raise m.c.ProbeFailure("buff_recipient_dispatcher_type")
 live["recipients"]=[{"entity_id":ctx["entity_id"],"dispatcher":own_dispatcher["pointer"],"kind":"self"}]
 live["boss_debuff_capture_ready"]=False
 training_ok=False
 if training_scope is not None:
  training_ok=training.matches(training_scope,own_entity_id=ctx["entity_id"],scene_id=scope["scene_id"],dungeon_sid=scope["dungeon_sid"],space_no=scope["space_no"])
  if not training_ok:raise m.c.ProbeFailure("buff_not_in_exact_training_scene")
  if m.w.scalar(s,m.a.optional(s,space,"_space_no",seed))!=training_scope["space_no"]:
   raise m.c.ProbeFailure("buff_training_scene_changed_during_preflight")
  scope["training_scope"]=dict(training_scope)
 scope["training_verified"]=training_ok
 live["training_verified"]=training_ok
 live["self_capture_ready"]=scope["pve_verified"] or training_ok
 live["ready"]=live["self_capture_ready"]
 live["reason"]="self_only_exact_training_validation" if training_ok else ("self_only_first_validation" if scope["pve_verified"] else "not_in_verified_pve_no_capture")
 if require_pve and not live["ready"]:raise m.c.ProbeFailure("buff_not_in_verified_pve")
 if observe_display_status:prepare_display_context(s,ctx,pe,decoder,result,observe_self_state=observe_self_state)
 return result

if __name__=="__main__":
 m.inspect_context=lambda s,ctx,pe,decoder:inspect_context(s,ctx,pe,decoder,require_pve=False)
 raise SystemExit(m.main())
