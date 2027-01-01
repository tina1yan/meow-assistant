"""Compiler-equal evidence for a distinct display-only Buff route; no game access."""
from pathlib import Path
import hashlib,json
from inspect_grey_lua import OPNAMES
from verify_buff_receive_contract import BASE,PINS,compile_only,local_mapping
from verify_pve_client_sync_source import binding,typed
from verify_pve_space_data_chain import compare_words
SOURCE=BASE/"source_hypotheses/buff_only_show_add.lua"
def compare_add(root,source):
 game=next(p for p in root["protos"] if p["path"]=="main.51")
 stock=compile_only(source)["protos"][0]
 mapping=local_mapping();mapping["21"]="SETTABLE"
 issues=[]
 if typed(stock["constants"])!=typed(game["constants"]):issues.append({"reason":"typed_constants"})
 for k in ("params","vararg","stack","upvalues"):
  if stock[k]!=game[k]:issues.append({"reason":"prototype_"+k})
 extras=[i for i,w in enumerate(stock["code"]) if OPNAMES[w&127]=="EXTRAARG"]
 if len(stock["code"])!=100 or len(game["code"])!=97 or len(extras)!=3 or stock["protos"] or game["protos"]:
  issues.append({"reason":"unsupported_shape"})
 else:issues.extend(compare_words(stock["code"],game["code"],mapping))
 if not binding(root,"main.51","add_only_show_buff",mapping):issues.append({"reason":"method_binding"})
 return {"passed":not issues,"issues":issues,"method":"add_only_show_buff","function":"main.51","stock_only_extraarg_pcs":extras,"source_sha256":hashlib.sha256(source).hexdigest()}
def verify():
 path,pin=PINS["local_buff_base"];raw=path.read_bytes()
 if hashlib.sha256(raw).hexdigest()!=pin:raise ValueError("local_buff_evidence_changed")
 result=compare_add(json.loads(raw)["chunk"],SOURCE.read_bytes())
 return {"kind":"offline_display_only_buff_contract/1","passed":result["passed"],"case":result,"evidence":{"path":str(path),"sha256":pin},"findings":["add_only_show_buff writes _only_show_buff keyed by Buff number and notifies G.gui_data_dispatcher with Buff-<recipient ID> and is_only_show=true.","This display-only notification is separate from server-player data_dispatcher event Buff; the current server-only collector does not observe this path.","The method uses caller fromer_id or falls back to self.id; display-path fromer_id alone is NOT proof of actual caster.","Static existence of this route does not prove either named three-second effect uses it or needs a separate replicated Buff record."],"game_process_access":False,"hook_started":False,"named_buff_id_mapping_verified":False,"missing_effect_cause_verified":False,"runtime_verified":False}
if __name__=="__main__":
 result=verify();out=BASE/"display_only_route_verification.json";out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
 print(json.dumps({"passed":result["passed"],"runtime_verified":False,"named_buff_id_mapping_verified":False}))
 raise SystemExit(0 if result["passed"] else 2)
