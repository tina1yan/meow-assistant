"""Optional bounded avatar HP reads inside an already user-started capture.

No handle opening, hooks, native calls or writes. Importing starts no work.
"""
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import struct
import time

import pve_actor_names as names
import pve_npc_attribute_semantics as semantics
from yylogs.manual_recording import atomic_json

MAX_AVATARS = 10
POLL_SECONDS = .5
READ_RACES = frozenset({'native_named_property_key_changed',
    'native_named_property_value_changed', 'native_named_property_group_changed',
    'map_backing_path_changed', 'member_health_attribute_changed'})


class MemberReadSession(names.a.c.PveSession):
    def __init__(self,api,handle,report):
        super().__init__(api,handle,report,max_calls=30000,max_bytes=2*1024*1024)
        self.deadline=time.monotonic()+.4

    def read(self,address,size):
        if time.monotonic()>=self.deadline:
            raise names.a.c.ProbeFailure("member_health_poll_deadline")
        return super().read(address,size)


def verify_avatar_attr_get(s,server,spec,seed):
    """Require this avatar's inherited getter to match the proven salt body."""
    address=int(server["pointer"],16)
    head=s.read(address,32)
    if server.get("tag")!=0x4c or head[8]!=12 or head[24]!=0x4b:
        raise names.a.c.ProbeFailure("member_health_server_layout")
    klass=int.from_bytes(head[16:24],"little")
    seen=set()
    guards=[(address,head)]
    method=None
    for _ in range(12):
        if klass in seen:raise names.a.c.ProbeFailure("member_health_class_cycle")
        seen.add(klass)
        kb=s.read(klass,72);guards.append((klass,kb))
        if kb[8]!=11 or kb[64]!=0x5a:
            raise names.a.c.ProbeFailure("member_health_class_layout")
        candidate=s.map_lookup(int.from_bytes(kb[56:64],"little"),"attr_get",seed)
        if candidate.get("tag")==0x46:
            method=candidate
            break
        if candidate.get("type") not in ("nil","missing"):
            raise names.a.c.ProbeFailure("member_health_getter_type")
        parent=names.a.c.lua.value(kb[40:56])
        if parent.get("tag")!=0x4b:break
        klass=int(parent["pointer"],16)
    if method is None:raise names.a.c.ProbeFailure("member_health_getter_unavailable")
    ptr=int(method["pointer"],16);cb=s.read(ptr,40);guards.append((ptr,cb))
    if cb[8]!=6:raise names.a.c.ProbeFailure("member_health_closure_layout")
    proto=int.from_bytes(cb[32:40],"little");pb=s.read(proto,72);guards.append((proto,pb))
    if pb[8]!=14 or s.string(int.from_bytes(pb[64:72],"little"))!=spec["source"]:
        raise names.a.c.ProbeFailure("member_health_getter_source")
    meta=int.from_bytes(pb[48:56],"little");mh=s.read(meta,32);guards.append((meta,mh))
    code=int.from_bytes(mh[24:32],"little");constants=int.from_bytes(mh[16:24],"little")
    raw=s.read(code,4*len(spec["words"]));guards.append((code,raw))
    if list(struct.unpack("<"+"I"*len(spec["words"]),raw))!=spec["words"]:
        raise names.a.c.ProbeFailure("member_health_getter_code_changed")
    for index,value in enumerate(spec["constants"]):
        slot=s.read(constants+16*index,16);guards.append((constants+16*index,slot))
        observed=semantics.w.scalar(s,names.a.c.lua.value(slot))
        if type(observed)!=type(value) or observed!=value:
            raise names.a.c.ProbeFailure("member_health_getter_constants_changed")
    for addr,before in guards:
        if s.read(addr,len(before))!=before:
            raise names.a.c.ProbeFailure("member_health_getter_changed")


def read_avatar_health(s,server,ctx,image_base,pe,spec):
    seed=ctx["seed"]
    verify_avatar_attr_get(s,server,spec,seed)
    # Same native decoder and signed-int64 leaf code as the verified Boss path.
    for rva,size,digest in ((0x216df20,512,semantics.CALLBACK_SHA),
            (0x4e77500,256,semantics.LEAF_SHAS["salt_argument_value"]),
            (0x4e77870,256,semantics.LEAF_SHAS["salt_integer_type_check"]),
            (0x4e77b60,256,semantics.LEAF_SHAS["salt_integer_extract"])):
        if hashlib.sha256(s.read(image_base+rva,size)).hexdigest()!=digest:
            raise names.a.c.ProbeFailure("member_health_salt_code_changed")
    root=names._property_root(s,server,seed,image_base,pe)
    if root is None:raise names.a.c.ProbeFailure("member_health_property_unavailable")
    attr=names._map_fields(s,root,("attr",),seed,image_base,pe).get("attr",{}).get("_scoped_gc_object")
    if not attr:raise names.a.c.ProbeFailure("member_health_attr_unavailable")
    values=names._map_fields(s,attr,("HP","HP_MAX","salt"),seed,image_base,pe)
    for key in ("HP","HP_MAX","salt"):
        row=values.get(key,{})
        if row.get("exact_key_verified") is not True or row.get("handler_rva")!="0x2ff2b41" or type(row.get("raw_value")) is not int:
            raise names.a.c.ProbeFailure("member_health_attr_type")
    hp=semantics.decode_salted_numeric(values["HP"]["raw_value"],values["salt"]["raw_value"])
    maximum=semantics.decode_salted_numeric(values["HP_MAX"]["raw_value"],values["salt"]["raw_value"])
    if not math.isfinite(hp) or not math.isfinite(maximum) or not 0<=hp<=maximum or maximum<=0:
        raise names.a.c.ProbeFailure("member_health_range")
    if (names._map_fields(s,attr,("HP","HP_MAX","salt"),seed,image_base,pe)!=values
            or names._property_root(s,server,seed,image_base,pe)!=root
            or names._map_fields(s,root,("attr",),seed,image_base,pe).get("attr",{}).get("_scoped_gc_object")!=attr):
        raise names.a.c.ProbeFailure("member_health_attribute_changed")
    return {"hp":hp,"hp_max":maximum,"numeric_representation":"verified_attr_get_signed_int64_xor_float64"}


def sample_member_health(s,ctx,scope,image_base,pe,spec,*,cursor=0,batch_size=MAX_AVATARS):
    if type(batch_size) is not int or not 1<=batch_size<=MAX_AVATARS:
        raise ValueError('member_health_batch_bound')
    seed=ctx["seed"]
    space=names.a.optional(s,ctx["game_globals"],"space",seed)
    def check_scene():
        if (ctx.get("entity_id")!=scope["own_entity_id"]
                or names.scalar_field(s,space,"_space_id",seed)!=scope["scene_id"]
                or names.scalar_field(s,space,"dungeon_sid",seed)!=scope["dungeon_sid"]
                or names.a.optional(s,ctx["game_globals"],"space",seed)!=space):
            raise names.a.c.ProbeFailure("member_health_scene_changed")
    check_scene()
    entities=names.a.optional(s,space,"_entities",seed)
    roster=[]
    for item in names.candidates.registry_entries(s,entities):
        classes=names.class_names(s,item[1])
        if names.AVATARS.intersection(classes) and "Npc" not in classes:
            roster.append(item)
    roster.sort(key=lambda item:item[0])
    package=s.lookup(ctx["globals"],"package",seed)
    loaded=names.a.optional(s,package,"loaded",seed)
    manager=names.a.optional(s,names.a.optional(s,loaded,"common.EntityManager",seed),"EntityManager",seed)
    registry=names.a.optional(s,manager,"_entities",seed)
    rows=[]
    count=min(batch_size,len(roster))
    for offset in range(count):
        entity,local=roster[(cursor+offset)%len(roster)]
        classes=names.class_names(s,local)
        if not names.AVATARS.intersection(classes) or "Npc" in classes:continue
        row={"entity_id":entity,"status":"gap","party_membership_verified":False}
        try:
            if names.scalar_field(s,local,"id",seed)!=entity:
                raise names.a.c.ProbeFailure("member_health_local_identity_changed")
            server_id=names.scalar_field(s,local,"entity_id",seed)
            server=names.a.optional(s,registry,server_id,seed) if isinstance(server_id,str) else {}
            server_classes=names.class_names(s,server) if names.a.exists(server) else []
            if (not names.AVATARS.intersection(server_classes) or "Npc" in server_classes
                    or names.scalar_field(s,server,"id",seed)!=server_id):
                raise names.a.c.ProbeFailure("member_health_server_identity_changed")
            for attempt in range(2):
                try:
                    value=read_avatar_health(s,server,ctx,image_base,pe,spec)
                    break
                except names.a.c.ProbeFailure as exc:
                    if attempt or exc.operation not in READ_RACES:raise
                    # A second read is allowed only inside this poll's original
                    # budget, after revalidating the same recipient and scene.
                    check_scene()
                    if (names.a.optional(s,entities,entity,seed)!=local
                            or names.a.optional(s,registry,server_id,seed)!=server
                            or names.scalar_field(s,local,'entity_id',seed)!=server_id
                            or names.scalar_field(s,server,'id',seed)!=server_id):
                        raise names.a.c.ProbeFailure('member_health_binding_changed')
                    row['read_race_retries']=1
            if (names.a.optional(s,entities,entity,seed)!=local
                    or names.a.optional(s,registry,server_id,seed)!=server
                    or names.scalar_field(s,local,"id",seed)!=entity
                    or names.scalar_field(s,local,"entity_id",seed)!=server_id
                    or names.scalar_field(s,server,"id",seed)!=server_id):
                raise names.a.c.ProbeFailure("member_health_binding_changed")
            row.update(value,status="observed",server_entity_id=server_id,identity_verified=True,
                observed_at=datetime.now().astimezone().isoformat())
        except (names.a.c.ProbeFailure,ValueError,KeyError,TypeError,AttributeError) as exc:
            row["reason"]=getattr(exc,"operation",str(exc))
        rows.append(row)
    check_scene()
    if names.a.optional(s,space,"_entities",seed)!=entities or names.a.optional(s,manager,"_entities",seed)!=registry:
        raise names.a.c.ProbeFailure("member_health_registry_changed")
    # Rotate the leading member even when the complete roster fits; a slow
    # poll must not repeatedly leave the same trailing recipients unavailable.
    return rows,(cursor+(count if count<len(roster) else 1))%max(1,len(roster))


def verify_health_binding(session,ctx,image_base,pe):
    binding=semantics.read_attribute_salt_binding(session,ctx,image_base,pe)
    if (binding.get("callback_code",{}).get("sha256")!=semantics.CALLBACK_SHA
            or {r.get("label"):r.get("sha256") for r in binding.get("leaf_code",[])}!=semantics.LEAF_SHAS):
        raise names.a.c.ProbeFailure("member_health_salt_binding_unverified")


class MemberHealthJournal:
    def __init__(self,folder,scope,config):
        self.folder=Path(folder)
        self.scope={k:scope[k] for k in ("scene_id","dungeon_sid","own_entity_id")}
        self.scope.update(session_id=self.folder.name,game_pid=config["game_pid"],
                          process_creation_ticks=int(config["game_creation_native_utc_ticks"]))
        self.spec=semantics.verify_static_salt_route()
        self.stream=(self.folder/"member_health.jsonl").open("x",encoding="utf-8")
        self.sequence=self.cursor=self.failures=0
        self.known=set()
        self.binding_verified=False
        self.next_poll=0
        self.observed=self.gaps=0
        self.last_reason=None
        self.last_counters={"read_calls_attempted":0,"requested_bytes":0,"bytes_transferred":0}

    def save_status(self,status):
        try:
            atomic_json(self.folder/"member_health_status.json",{
                **self.scope,"schema":"yylogs.member-health-status/1","status":status,
                "failures":self.failures,"observed_samples":self.observed,
                "gap_samples":self.gaps,"journal_rows":self.sequence,
                "sampling_policy":{"max_avatars_per_poll":MAX_AVATARS,"poll_seconds":POLL_SECONDS,
                    "poll_deadline_seconds":.4,"poll_read_calls":30000,"poll_read_bytes":2*1024*1024},
                "binding_verified":self.binding_verified,"reason":self.last_reason,
                "values_filled":False,"live_validated":False,
                "game_function_called":False})
        except OSError:pass

    def observe(self,api,handle,ctx,image_base,pe,*,scheduled=False):
        if (not scheduled and time.monotonic()<self.next_poll) or self.sequence>=1450:return
        self.next_poll=time.monotonic()+POLL_SECONDS
        counters={"read_calls_attempted":0,"requested_bytes":0,"bytes_transferred":0}
        self.last_counters=counters
        began=datetime.now().astimezone().isoformat()
        try:
            session=MemberReadSession(api,handle,counters)
            if not self.binding_verified:
                verify_health_binding(session,ctx,image_base,pe)
                self.binding_verified=True
            rows,self.cursor=sample_member_health(session,ctx,self.scope,image_base,pe,self.spec,cursor=self.cursor)
            self.known.update(row["entity_id"] for row in rows)
            self.sequence+=1
            self.stream.write(json.dumps({"schema":"yylogs.member-health/1",**self.scope,
                "sequence":self.sequence,"timestamp":datetime.now().astimezone().isoformat(),
                "read_started_at":began,"actors":rows,"game_function_called":False,
                "read_counters":counters},ensure_ascii=False,allow_nan=False,separators=(",",":"))+"\n")
            self.stream.flush()
            self.observed+=sum(row.get("status")=="observed" for row in rows)
            self.gaps+=sum(row.get("status")=="gap" for row in rows)
            self.last_reason=next((row.get("reason") for row in rows if row.get("status")=="gap"),None)
            self.save_status("observed" if any(row.get("status")=="observed" for row in rows) else "read_gap")
        except (names.a.c.ProbeFailure,ValueError,OSError,KeyError,TypeError,AttributeError) as exc:
            self.failures+=1;self.cursor+=1
            reason=getattr(exc,"operation",str(exc))
            self.last_reason=reason
            if self.known and not self.stream.closed:
                try:
                    self.sequence+=1
                    self.stream.write(json.dumps({"schema":"yylogs.member-health/1",**self.scope,
                        "sequence":self.sequence,"timestamp":datetime.now().astimezone().isoformat(),
                        "actors":[{"entity_id":entity,"status":"gap","reason":reason} for entity in sorted(self.known)[:MAX_AVATARS]],
                        "game_function_called":False},ensure_ascii=False,separators=(",",":"))+"\n")
                    self.stream.flush()
                    self.gaps+=min(MAX_AVATARS,len(self.known))
                except OSError:pass
            self.save_status("read_gap")

    def close(self):
        if not self.stream.closed:
            self.stream.close()
            self.save_status("closed")
