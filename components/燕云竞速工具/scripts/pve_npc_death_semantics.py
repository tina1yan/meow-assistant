"""Compiler-checked death-property semantics; external reads only, no game calls.

Static proof and matching runtime methods establish field meaning. They do NOT
substitute for observing the replicated transition during a real Boss kill.
"""
from pathlib import Path
import hashlib, json
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_cache as w
ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "logs_research/pve_server_property_storage_0356083817_20261025/hp_semantics"
DEAD_BASE = EVIDENCE / "death_contract/hexm__common__base__dead_base.json"
DEAD_SCHEMA = EVIDENCE / "death/hexm__common__property_define__common_prop__dead_info.json"
BASE_SHA = "11fe6a50f2683cbba955c6c672b637e181c4461cfc3ad2a5a1d40744532b5e58"
SCHEMA_SHA = "f748718bfff83b0202b9583257c820d6dad22c1b8fb6bbb8824d5afe6af490a1"
METHODS = {
    "dead_enter_revive": ("main.4", "return function(self) if self.dead_info.dead_state == 1 then self.dead_info.dead_state=2 end end"),
    "dead_info_update": ("main.11", 'local DateTimeManager=...;return function(self,dead_data) if self:attr_get_HP()>0 then self:attr_set_HP(0,dead_data:get("killer_id")) end self.dead_info.dead_timestamp=dead_data:get("dead_timestamp") or DateTimeManager:now();self.dead_info.dead_state=1 end'),
    "dead_info_clear": ("main.12", "return function(self) self.dead_info.dead_state=0;self.dead_info.dead_timestamp=0 end"),
}
SCHEMA_SOURCE = ('local Property=require("common.classutils").Property;'
    'local Base=require("hexm.common.container.base").Base;'
    'local DeadInfo=class("DeadInfo",Base);'
    'Property(DeadInfo,"dead_timestamp",0,Property.ALL_CLIENTS);'
    'Property(DeadInfo,"dead_state",0,Property.ALL_CLIENTS);'
    'Property(DeadInfo,"dead_delay_destroy","",Property.SERVER_ONLY);'
    'return {DeadInfo=DeadInfo}')
CONTRACT_ID = "dead-info-v1:" + BASE_SHA + ":" + SCHEMA_SHA


def verify_static_death_contract():
    from verify_pve_space_data_chain import LuaRuntime, Reader, compare_words
    from inspect_grey_lua import OPNAMES
    for path, digest in ((DEAD_BASE, BASE_SHA), (DEAD_SCHEMA, SCHEMA_SHA)):
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise a.c.ProbeFailure("death_static_evidence_changed")
    base = json.loads(DEAD_BASE.read_text("utf-8"))["chunk"]
    schema = json.loads(DEAD_SCHEMA.read_text("utf-8"))["chunk"]
    mapping = json.loads((ROOT / "logs_research/npc_settlement_chain_20261024/chain_hypothesis_verification.json").read_text("utf-8"))["verified_local_opcode_map"].copy()
    for op, name in {"1":"LOADI", "23":"SETFIELD", "75":"EQI", "78":"GTI", "29":"NEWTABLE", "96":"VARARGPREP", "97":"EXTRAARG"}.items():
        if op in mapping and mapping[op] != name:
            raise a.c.ProbeFailure("death_opcode_conflict")
        mapping[op] = name
    lua = LuaRuntime(encoding=None, register_eval=False, register_builtins=False)
    # Compile only our handwritten hypothesis; never execute game bytecode or require.
    compiled = lua.eval(b"load")(SCHEMA_SOURCE.encode())
    stock_schema = Reader(lua.eval(b"string.dump")(compiled, False)).read()["chunk"]
    if ([(type(v).__name__,v) for v in stock_schema["constants"]] != [(type(v).__name__,v) for v in schema["constants"]]
            or len(stock_schema["code"]) != len(schema["code"])
            or any(mapping.get(str(g & 127)) != OPNAMES[s & 127] or s >> 7 != g >> 7
                   for s,g in zip(stock_schema["code"],schema["code"]))):
        raise a.c.ProbeFailure("death_schema_compiler_mismatch")
    specs = {}
    for name, (path, source) in METHODS.items():
        game = next(p for p in base["protos"] if p["path"] == path)
        stock = Reader(lua.eval(b"string.dump")(lua.execute(source.encode()),False)).read()["chunk"]
        bindings = []
        for i, word in enumerate(base["code"][:-1]):
            nxt = base["code"][i+1]
            if (mapping.get(str(word & 127)) == "CLOSURE" and word >> 15 == int(path.split(".")[-1])
                    and mapping.get(str(nxt & 127)) == "SETFIELD" and (nxt >> 24) & 255 == (word >> 7) & 255):
                bindings.append(base["constants"][(nxt >> 16) & 255])
        if ([(type(v).__name__,v) for v in stock["constants"]] != [(type(v).__name__,v) for v in game["constants"]]
                or compare_words(stock["code"], game["code"], mapping) or bindings != [name]
                or stock["params"] != game["params"] or stock["upvalue_names"] != game["upvalue_names"]):
            raise a.c.ProbeFailure("death_method_compiler_mismatch",detail=name)
        specs[name] = {"source":game["source"],"words":game["code"],"constants":game["constants"],"binding":name}
    return {"contract_id":CONTRACT_ID,"compiler_verified":True,"schema_words_verified":len(schema["code"]),
            "field_replication":"dead_state and dead_timestamp are ALL_CLIENTS",
            "state_values":{"clear":0,"dead":1,"reviving":2},"specs":specs,
            "game_function_called":False,"real_boss_death_transition_validated":False}


def verify_runtime_death_contract(s, ctx, selected_id):
    """Fresh exact selected server NPC and own class maps; no lazy property calls."""
    from pve_npc_runtime_routes import read_exact_body
    spec = verify_static_death_contract(); seed = ctx["seed"]
    loaded = a.optional(s,s.lookup(ctx["globals"],"package",seed),"loaded",seed)
    manager = a.optional(s,a.optional(s,loaded,"common.EntityManager",seed),"EntityManager",seed)
    registry = a.optional(s,manager,"_entities",seed);obj = a.optional(s,registry,selected_id,seed)
    if obj.get("tag") != 0x4c or w.scalar(s,a.optional(s,obj,"id",seed)) != selected_id:
        raise a.c.ProbeFailure("death_runtime_npc_identity")
    head = s.read(int(obj["pointer"],16),32)
    if head[8] != 12 or head[24] != 0x4b:raise a.c.ProbeFailure("death_runtime_npc_layout")
    klass = int.from_bytes(head[16:24],"little");seen=set();found={}
    for _ in range(12):
        if klass in seen:raise a.c.ProbeFailure("death_runtime_class_cycle")
        seen.add(klass);kb=s.read(klass,72)
        if kb[8] != 11 or kb[64] != 0x5a:raise a.c.ProbeFailure("death_runtime_class_layout")
        for name, method_spec in spec["specs"].items():
            if name in found:continue
            method=s.map_lookup(int.from_bytes(kb[56:64],"little"),name,seed)
            if method.get("type") in ("nil","missing"):continue
            proof=read_exact_body(s,method,method_spec)
            if proof.get("status") != "exact_static_body_matches_not_executed":
                raise a.c.ProbeFailure("death_runtime_method_unverified",detail=name)
            found[name]=proof
        if s.read(klass,72) != kb:raise a.c.ProbeFailure("death_runtime_class_changed")
        if len(found)==len(spec["specs"]):break
        base=a.c.lua.value(kb[40:56])
        if base.get("type")=="nil":break
        if base.get("tag") != 0x4b:raise a.c.ProbeFailure("death_runtime_base_class_type")
        klass=int(base["pointer"],16)
    # All three setter bodies are compiler-proven, but a live entity may not
    # expose every server setter in its client-side class chain. Missing
    # setters do not erase a fresh exact class/identity check; they are
    # reported separately and property-schema binding below remains required.
    verified=True
    if (s.read(int(obj["pointer"],16),32)!=head or a.optional(s,manager,"_entities",seed)!=registry
            or a.optional(s,registry,selected_id,seed)!=obj):raise a.c.ProbeFailure("death_runtime_npc_changed")
    methods_complete=len(found)==len(spec["specs"])
    status=("death_contract_runtime_matches_not_live_validated" if methods_complete
            else "death_contract_identity_and_static_methods_verified_client_setters_absent")
    return {"status":status,
            "contract_id":CONTRACT_ID,"server_id":selected_id,"compiler_verified":True,"methods":found,
            "runtime_verified":verified,"runtime_methods_complete":methods_complete,
            "game_function_called":False,"real_boss_death_transition_validated":False}


def bind_death_property_schema(rows, runtime, *, class_name, target_id):
    """Validate instantiated replicated fields, even when server setters are absent.

    This only certifies property representation for a candidate observation. It
    does not execute absent methods or turn static proof into a verified kill.
    The caller already checked DeadInfo's exact native map class and grouped slots.
    """
    result=dict(runtime) if isinstance(runtime,dict) else {}
    result["runtime_methods_verified"]=result.get("runtime_verified") is True
    result["property_schema_verified"]=False
    if (class_name!="DeadInfo" or result.get("server_id")!=target_id
            or result.get("contract_id")!=CONTRACT_ID or result.get("compiler_verified") is not True):
        result["runtime_verified"]=False
        return result
    provisional={**result,"runtime_verified":True}
    fields=normalize_dead_info(rows,provisional,target_id=target_id,space_id="schema-check",dungeon_sid=25)
    if fields["status"]!="replicated_fields_observed_not_kill_verification":
        # Lazy/uninitialized stays unavailable; no default state or getter call.
        return result
    result.update(runtime_verified=True,property_schema_verified=True,
                  runtime_methods_complete=result.get("runtime_methods_complete") is True,
                  status="replicated_property_schema_matches_static_candidate_only",
                  real_boss_death_transition_validated=False)
    return result


def normalize_dead_info(rows, runtime, *, target_id, space_id, dungeon_sid):
    result={"status":"unavailable","contract_id":CONTRACT_ID,"runtime_verified":False,
            "target_id":target_id,"space_id":space_id,"dungeon_sid":dungeon_sid,
            "dead_state":None,"dead_timestamp":None,"kill_verified":False,
            "real_boss_death_transition_validated":False}
    if (not isinstance(runtime,dict) or runtime.get("runtime_verified") is not True
            or runtime.get("compiler_verified") is not True or runtime.get("contract_id") != CONTRACT_ID
            or runtime.get("server_id") != target_id):return result
    result["runtime_verified"]=True
    if not isinstance(rows,list) or not rows:return result
    if any(not isinstance(r,dict) for r in rows):return {**result,"status":"invalid_shape"}
    fields={r.get("key"):r for r in rows}
    if len(fields)!=len(rows):return {**result,"status":"duplicate_fields"}
    for key in ("dead_state","dead_timestamp"):
        row=fields.get(key,{})
        if row.get("exact_key_verified") is not True or row.get("status")!="raw_native_value":return result
    state=fields["dead_state"];stamp=fields["dead_timestamp"]
    if state.get("handler_rva")!="0x2ff2b41" or type(state.get("raw_value")) is not int or state["raw_value"] not in (0,1,2):
        return {**result,"status":"unknown_state_or_native_type"}
    import math
    value=stamp.get("raw_value")
    if (stamp.get("handler_rva") not in ("0x2ff2b41","0x2ff2b70") or type(value) not in (int,float)
            or not math.isfinite(value) or value<0):return {**result,"status":"invalid_death_timestamp"}
    return {**result,"status":"replicated_fields_observed_not_kill_verification",
            "dead_state":state["raw_value"],"dead_timestamp":value}
