"""Bounded helpers directly called by the freshly named native dispatch entry.
No target calls, state/payload reads, Hook, scans, privileges or retries.
"""
from yylogs.runtime_scope import is_supported_pve_sid
from pathlib import Path
import json, struct
import probe_readonly_buff_dispatcher_metadata as m
b,n,c=m.b,m.n,m.c
EXPECTED_PREFIX="120e6574163ff4a4db04d836a2450affe898e06f1ddde838c817336e848f64a0"
SITES=((0x3168472,512,"argument_type_helper"),
       (0x31684b6,256,"argument_count_helper"),
       (0x31684ca,512,"argument_top_helper"),
       (0x31684d2,2048,"native_dispatch_body"))
BODY_SITES=((0x3166292,512,"stack_slot_to_value"),)
original_inspect=m.inspect_context

def inspect_context(s,ctx,pe,decoder):
 result=original_inspect(s,ctx,pe,decoder)
 sample=result["classes"]["native_dispatcher"].get("code_sample")
 if sample is None or sample["sha256"]!=EXPECTED_PREFIX:
  raise c.ProbeFailure("buff_dispatcher_prefix_changed")
 code=bytes.fromhex(sample["code_hex"]);start=int(sample["rva"],16)
 base=s.api.main_module(s.handle,str(pe.path))
 result["direct_helper_samples"]=[]
 for site,size,label in SITES:
  offset=site-start
  if offset<0 or offset+5>len(code) or code[offset]!=0xe8:
   raise c.ProbeFailure("buff_dispatcher_not_direct_call")
  target=site+5+struct.unpack_from("<i",code,offset+1)[0]
  item=b.read_code(s,base,pe,target,label,decoder,size)
  item["derived_from_call_rva"]=hex(site)
  result["direct_helper_samples"].append(item)
 body=next(x for x in result["direct_helper_samples"] if x["label"]=="native_dispatch_body")
 if body["sha256"]!="624c149779a41a60f96bd4bc161288041cb45d313fabf28273afeb955d87fdad":
  raise c.ProbeFailure("buff_dispatch_body_changed")
 bodycode=bytes.fromhex(body["code_hex"]);bodystart=int(body["rva"],16)
 for site,size,label in BODY_SITES:
  offset=site-bodystart
  if bodycode[offset]!=0xe8: raise c.ProbeFailure("buff_body_not_direct_call")
  target=site+5+struct.unpack_from("<i",bodycode,offset+1)[0]
  item=b.read_code(s,base,pe,target,label,decoder,size)
  item["derived_from_call_rva"]=hex(site)
  result["direct_helper_samples"].append(item)
 # The type helper directly calls the shared index-to-value routine. Verify its
 # pinned historical code rather than trusting the old address by itself.
 helper=next(x for x in result["direct_helper_samples"] if x["label"]=="argument_type_helper")
 offset=0x4e6fde9-int(helper["rva"],16);raw=bytes.fromhex(helper["code_hex"])
 if raw[offset]!=0xe8: raise c.ProbeFailure("buff_type_not_direct_call")
 target=0x4e6fde9+5+struct.unpack_from("<i",raw,offset+1)[0]
 item=b.read_code(s,base,pe,target,"stack_index_to_value",decoder,512)
 expected=next(sha for name,rva,size,sha in b.HELPERS if name=="index_to_value")
 if item["sha256"]!=expected: raise c.ProbeFailure("buff_index_helper_changed")
 result["direct_helper_samples"].append(item)
 # Copy current own dispatcher identity metadata for a later, separately gated
 # callback diagnostic. No Buff values are read here.
 seed=ctx["seed"]
 own_dispatcher=m.a.optional(s,ctx["server_player"],"data_dispatcher",seed)
 local_dispatcher=m.a.optional(s,ctx["player"],"data_dispatcher",seed)
 space=m.a.optional(s,ctx["game_globals"],"space",seed)
 scene=m.w.scalar(s,m.a.optional(s,space,"_space_id",seed))
 sid=m.w.scalar(s,m.a.optional(s,space,"dungeon_sid",seed))
 result["callback_diagnostic_context"]={"seed":seed,"G":ctx["game_globals"]["pointer"],
  "global_state":s.report["root"]["global_state"],"own_entity_id":ctx["entity_id"],
  "server_dispatcher":own_dispatcher,"local_dispatcher":local_dispatcher,
  "scene_id":scene,"dungeon_sid":sid,"space_no":m.w.scalar(s,m.a.optional(s,space,"_space_no",seed)),"pve_verified":is_supported_pve_sid(sid),
  "current_capture_scope":"self_only_no_boss_identity_yet","hook_started":False}
 if m.a.optional(s,ctx["server_player"],"data_dispatcher",seed)!=own_dispatcher or m.a.optional(s,ctx["player"],"data_dispatcher",seed)!=local_dispatcher:
  raise c.ProbeFailure("buff_current_dispatcher_changed")
 return result

if __name__=="__main__":
 m.inspect_context=inspect_context
 raise SystemExit(m.main())
