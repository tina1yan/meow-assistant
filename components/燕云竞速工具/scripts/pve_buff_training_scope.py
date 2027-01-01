"""Exact-scene, self-only training diagnostic; not a blanket SID -1 allowance."""
from pve_damage_capture_scope import SUPPORTED_TRAINING_SPACE_NOS

def validate(spec):
 if not isinstance(spec,dict) or spec.get("kind")!="self_buff_training_probe":
  raise ValueError("buff_training_scope_kind")
 if spec.get("user_confirmed_location")!="training_dummy":raise ValueError("buff_training_confirmation")
 if type(spec.get("dungeon_sid")) is not int or spec["dungeon_sid"]!=-1:raise ValueError("buff_training_sid")
 if type(spec.get("space_no")) is not int or spec["space_no"] not in SUPPORTED_TRAINING_SPACE_NOS:
  raise ValueError("buff_training_space_no")
 for key in ("scene_id","own_entity_id"):
  if not isinstance(spec.get(key),str) or not spec[key].strip():raise ValueError("buff_training_identity")
 return spec

def matches(spec,*,own_entity_id,scene_id,dungeon_sid,space_no):
 validate(spec)
 return (spec["own_entity_id"]==own_entity_id and spec["scene_id"]==scene_id
  and type(dungeon_sid) is int and dungeon_sid==spec["dungeon_sid"]
  and type(space_no) is int and space_no==spec["space_no"])
