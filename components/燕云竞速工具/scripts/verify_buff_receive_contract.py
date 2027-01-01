"""Compiler-equal offline Buff receive contracts, not runtime Hook support.
Never executes game Lua, invokes a game function, or accesses a game process.
Opcode additions are scoped to the exact compiler-equal methods below only.
"""
from pathlib import Path
import argparse, hashlib, json
from inspect_grey_lua import walk
from verify_pve_combat_stat_schema import compile_only, opcode_map
from verify_pve_client_sync_source import binding, compare_proto, typed
from verify_pve_space_data_chain import compare_words
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs_research/rdps_buff_hook_route_20261026"
PINS = {
 "local_buff_base": (BASE/"static/hexm__client__entities__local__common_members__buff_base.json", "e4802d8258e27bf8739c9f4f6835f8ec153be47d1eb6178f2e0ec4fe1ec90081"),
 "buff_base": (BASE/"static/hexm__client__entities__server__common_members__buff_base.json", "5b2d72928469be1624ee507006dbe21a83435bca16a25d6581ba41f2b42d1d22"),
 "setattr": (BASE/"receiver/hexm__client__entities__server__common_members__setattr_base.json", "7ffecfc1af672214d180a3d6e7655877fab90a8fb4cbc299ff81cac124d9e483"),
 "buff": (ROOT/"logs_research/rdps_debuff_chain_0356083817_20261024/static/supplement/hexm__client__entities__local__buff__buff.json", "d821d451532aa31cec682ab40e081e302a32f8dd1e11f658dfcda1b87deca78a"),
}
HYPOTHESES = [
 ("listener", "buff_base", "main.1", "__post_component__", b'return function(self,bdict) self._buff_dispatch_listener=self.data_dispatcher:add_by_cbname("Buff",self,"_handle_buff_data_event") end'),
 ("replicated_lookup", "buff_base", "main.4", "get_buff_data", b'return function(self,buff_id) if not self.buffs_data then return nil end local res=self.buffs_data.ac_buffs:get(buff_id) if res ~= nil then return res end return self.buffs_data.oc_buffs:get(buff_id) end'),
 ("bag_forwarding", "setattr", "main.13", "on_bag_setattr", b'return function(self,event_key,data) self:_dispatch_data_event(event_key,data) end'),
 ("debuff_classification", "buff", "main.13", "get_is_debuff", b'return function(self) return self:get_sys_data():get("buff_estimate") == 2 end'),
]
def local_mapping():
 mapping = opcode_map()
 mapping.update({"8":"LOADNIL", "14":"GETTABLE", "15":"GETI", "71":"EQ", "75":"EQI", "81":"TESTSET"})
 return mapping

def compare_case(root, function_path, method, source):
 mapping = local_mapping()
 game = next(p for p in walk(root) if p["path"] == function_path)
 stock = compile_only(source)["protos"][0]
 issues = compare_proto(stock, game, mapping)
 method_bound = binding(root, function_path, method, mapping)
 if not method_bound:
  issues.append({"reason":"method_binding"})
 return {"passed":not issues, "issues":issues, "method":method,
         "method_binding_verified":method_bound, "function":function_path,
         "game_instruction_count":len(game["code"]), "source_lines":[game["line"],game["endline"]],
         "hypothesis_sha256":hashlib.sha256(source).hexdigest()}

def compare_source_update(root, source, method="handle_buff_modify_property"):
 """Exact leaf proof; only stock PC 9 EXTRAARG relocation is allowed here."""
 mapping = local_mapping()
 game = next(p for p in walk(root) if p["path"] == "main.29")
 stock = compile_only(source)["protos"][0]
 issues = []
 if typed(stock["constants"]) != typed(game["constants"]):
  issues.append({"reason":"typed_constants"})
 for key in ("params", "vararg", "stack", "upvalues"):
  if stock[key] != game[key]:
   issues.append({"reason":"prototype_"+key})
 from inspect_grey_lua import OPNAMES
 extras = [i for i,w in enumerate(stock["code"]) if OPNAMES[w&127] == "EXTRAARG"]
 if len(stock["code"]) != 51 or len(game["code"]) != 50 or extras != [9] or stock["protos"] or game["protos"]:
  issues.append({"reason":"unsupported_source_update_relocation"})
 else:
  issues.extend(compare_words(stock["code"],game["code"],mapping))
 bound = binding(root,"main.29",method,mapping)
 if not bound:
  issues.append({"reason":"method_binding"})
 return {"name":"incoming_source_stack_update", "passed":not issues,
         "issues":issues, "method":method, "function":"main.29",
         "method_binding_verified":bound, "game_instruction_count":len(game["code"]),
         "source_lines":[game["line"],game["endline"]],
         "hypothesis_sha256":hashlib.sha256(source).hexdigest(),
         "stock_only_extraarg_pcs":extras}

def compare_receive_handler(root, source):
 mapping = local_mapping()
 mapping["16"] = "GETFIELD"
 game = next(p for p in walk(root) if p["path"] == "main.3")
 stock = compile_only(source)["protos"][0]
 issues = []
 if typed(stock["constants"]) != typed(game["constants"]):
  issues.append({"reason":"typed_constants"})
 for key in ("params", "vararg", "stack", "upvalues"):
  if stock[key] != game[key]:
   issues.append({"reason":"prototype_"+key})
 from inspect_grey_lua import OPNAMES
 extras = [i for i,w in enumerate(stock["code"]) if OPNAMES[w&127] == "EXTRAARG"]
 if len(stock["code"]) != 226 or len(game["code"]) != 225 or extras != [158] or stock["protos"] or game["protos"]:
  issues.append({"reason":"unsupported_receive_handler_relocation"})
 else:
  issues.extend(compare_words(stock["code"],game["code"],mapping))
 bound = binding(root,"main.3","_handle_buff_data_event",mapping)
 if not bound: issues.append({"reason":"method_binding"})
 return {"name":"full_buff_receive_handler", "passed":not issues, "issues":issues,
         "method":"_handle_buff_data_event", "function":"main.3",
         "method_binding_verified":bound, "game_instruction_count":len(game["code"]),
         "source_lines":[game["line"],game["endline"]],
         "hypothesis_sha256":hashlib.sha256(source).hexdigest(),
         "stock_only_extraarg_pcs":extras}

def verify():
 roots, evidence = {}, []
 for label,(path,pin) in PINS.items():
  raw = path.read_bytes()
  digest = hashlib.sha256(raw).hexdigest()
  if digest != pin: raise ValueError("static_source_changed:"+label)
  roots[label] = json.loads(raw)["chunk"]
  evidence.append({"path":str(path), "sha256":digest})
 cases = []
 for name,label,path,method,source in HYPOTHESES:
  cases.append(dict(compare_case(roots[label],path,method,source), name=name))
 dispatch = (BASE/"real_dispatch_hypothesis.lua").read_bytes()
 cases.append(dict(compare_case(roots["setattr"],"main.7","_real_dispatch_data_event",dispatch),name="data_dispatch"))
 source_update = (BASE/"source_hypotheses/buff_modify_property.lua").read_bytes()
 cases.append(compare_source_update(roots["local_buff_base"],source_update))
 receive_handler = (BASE/"source_hypotheses/buff_receive_handler.lua").read_bytes()
 cases.append(compare_receive_handler(roots["buff_base"],receive_handler))
 return {
  "kind":"offline_buff_receive_contract/1", "passed":all(c["passed"] for c in cases),
  "cases":cases, "source_evidence":evidence,
  "collection_scope":{"recipient":"self or verified current-scene boss", "self_effects":"all statuses", "boss_effects":"buff_estimate == 2", "caster_filter":None, "teammate_recipient_capture":False},
  "findings":[
   "get_buff_data reads ac_buffs first and oc_buffs second; it does not directly read BuffBagServer.",
   "on_bag_setattr forwards to _dispatch_data_event; _real_dispatch_data_event dispatches to server and local entity data dispatchers.",
   "_handle_buff_data_event takes (self,event,data), reads data.ID rather than bag.ID, handles insert/delete/modify/update, and receives the raw map_obj before downstream stack-event gating.",
   "handle_buff_modify_property dispatches only when charge_level changes, and uses incoming new_buff.fromid; it is not a complete source-change observation boundary.",
   "The same dispatch also fans out to GUI routes; capturing multiple fanout branches would create duplicate observations.",
   "get_is_debuff compares buff_estimate with 2; missing classification must not be inferred as a debuff.",
  ],
  "game_process_access":False, "game_bytecode_executed":False, "hook_started":False,
  "runtime_method_verified":False, "boss_identity_verified":False,
  "live_scope_filter_integrated":False, "buff_capture_implemented":False,
  "full_coverage_verified":False, "rdps_supported":False,
  "remaining":["Native call boundary and parameter layout are not verified for Buff callbacks.",
   "Static declarations do not prove all self buffs or boss debuffs are received or visible.",
   "Removal events need the same verified Buff-number classification as addition; do not drop removal merely because its payload lacks buff_estimate.",
   "Use exactly one receive branch, not repeated entity/local/GUI fanout, for any future journal."]}

def main():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument("--out",type=Path,default=BASE/"receive_contract_verification.json")
 args=ap.parse_args()
 report=verify()
 args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(json.dumps({"passed":report["passed"],"cases":len(report["cases"]),"runtime_verified":False}))
 if not report["passed"]:raise SystemExit(1)
if __name__=="__main__":main()
