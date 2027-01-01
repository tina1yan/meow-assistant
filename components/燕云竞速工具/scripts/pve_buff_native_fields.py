"""Exact replicated Buff native fields, not events, coverage or rDPS.
Reuses the existing code-pinned area_map reader; no getters or game calls.
Only a selected local-player Buff or separately verified Boss Debuff may call
this helper. Caller owns recipient/scene identity verification.
"""
import hashlib
from pathlib import Path
import pve_npc_property_schema as native
import watch_readonly_pve_target_buffs as actors

a,w,c=native.a,native.w,native.a.c
KEY_GROUPS=(("ID","No","fromid","charge_level"),
            ("skill_id","level","duration","start_ts"))
BUFF_CLASSES=frozenset(("BuffAC","BuffOC","BuffItem"))

# All mutable-data consistency guards in this decoder AND its exact-key native
# helper. These invalidate ONE item, not the schema/code proof or the session.
# Deliberately exclude *_key_equality_changed and *_value_reader_changed:
# those compare executable code hashes and must still terminate the channel.
SNAPSHOT_DATA_RACES = frozenset((
    "area_map_instance_changed", "area_map_class_changed", "map_backing_path_changed",
    "native_property_string_changed", "native_property_string_header_changed",
    "buff_native_group_changed", "buff_native_string_changed",
    "buff_native_string_type_changed", "buff_native_path_changed",
    "native_named_property_value_changed", "native_named_property_key_changed",
    "native_named_property_node_changed", "native_named_property_bucket_changed",
    "native_named_property_group_changed", "native_named_property_schema_changed",
))


def decode_string_field(s,row,override):
    """Do not confuse a native string pointer with a Lua TString pointer."""
    if row.get("key") not in ("ID","fromid") or row.get("exact_key_verified") is not True:
        return row
    if row.get("handler_rva") != "0x2ff2ba0":
        return row
    index=row.get("index")
    if type(index) is not int or not 0<=index<512:
        raise c.ProbeFailure("buff_native_string_index")
    dp=s.read(override+0x18,8);data=int.from_bytes(dp,"little")
    slot=s.read(data+index*16,16)
    if slot[8]!=row.get("native_kind"):
        raise c.ProbeFailure("buff_native_string_type_changed")
    value=native.read_bounded_native_string(s,int.from_bytes(slot[:8],"little"))
    if s.read(data+index*16,16)!=slot or s.read(override+0x18,8)!=dp:
        raise c.ProbeFailure("buff_native_string_changed")
    return dict(row,status="native_string_value",raw_value=value)

def read_fields(s,obj,seed,image_base,pe,*,recipient_verified=False):
    if recipient_verified is not True:
        raise c.ProbeFailure("buff_native_recipient_not_verified")
    names=actors.class_names(s,obj)
    if not names or names[0] not in BUFF_CLASSES:
        raise c.ProbeFailure("buff_native_wrong_class")
    metadata=native.read_map_native_metadata(s,obj,seed,image_base,pe.image_size)
    lookup=native.read_area_map_lookup_code(s,{"map_native_metadata":metadata},image_base,pe)
    backing=native.read_map_native_backing(s,obj,metadata,lookup,image_base,pe.image_size)
    slots={row["label"]:row for row in backing["slots"]}
    if slots.get("override_property_value",{}).get("sha256")!="170b1082e41594244df59e1599b5768d3280947ba554f2f8dc83959067e0375c":
        raise c.ProbeFailure("buff_native_value_reader_changed")
    addr=int(obj["pointer"],16);head=s.read(addr,64);payload=s.read(addr+64,16)
    if head[8]!=12 or payload[:2]!=s.read(image_base+0x58fcdfc,2):
        raise c.ProbeFailure("buff_native_instance_layout")
    ptr=int.from_bytes(payload[8:16],"little");sp=s.read(ptr+0x20,8);state=int.from_bytes(sp,"little")
    members=s.read(state+0x10,16);override=int.from_bytes(members[8:16],"little")
    if not override:
        return {"status":"no_override_source_unknown","fields":{},"source_entity_id":None,"events_captured":False}
    sb=s.read(override+0x10,8);schema=int.from_bytes(sb,"little")
    if not schema:
        return {"status":"no_schema_source_unknown","fields":{},"source_entity_id":None,"events_captured":False}
    header=s.read(schema,56);rows=[]
    for keys in KEY_GROUPS:
        rows.extend(native.read_native_named_properties(s,override,schema,header,seed,image_base,pe.image_size,keys))
    rows=[decode_string_field(s,row,override) for row in rows]
    # A second exact-key pass detects changes across the two groups/string
    # copies; these remain observations, not atomic server transactions.
    for keys in KEY_GROUPS:
        again=native.read_native_named_properties(s,override,schema,header,seed,image_base,pe.image_size,keys)
        again=[decode_string_field(s,row,override) for row in again]
        first=[row for row in rows if row["key"] in keys]
        if again!=first: raise c.ProbeFailure("buff_native_group_changed")
    fields={row["key"]:row["raw_value"] for row in rows if row.get("exact_key_verified") is True and "raw_value" in row}
    source=fields.get("fromid")
    if not isinstance(source,str) or not source.strip():source=None
    if s.read(addr,64)!=head or s.read(addr+64,16)!=payload or s.read(ptr+0x20,8)!=sp or s.read(state+0x10,16)!=members or s.read(override+0x10,8)!=sb or s.read(schema,56)!=header:
        raise c.ProbeFailure("buff_native_path_changed")
    return {"status":"named_buff_fields_observed_not_events","class_names":names,
            "fields":fields,"field_statuses":rows,"source_entity_id":source,
            "source_status":"reported_unverified" if source else "unknown",
            "events_captured":False,"coverage_verified":False,"rdps_supported":False}
