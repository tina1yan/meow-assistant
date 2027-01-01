"""Offline hypotheses compiled with Lua54; NEVER loads game bytecode in Lua.
Compare constants with types, ALL operand bits, and relocated branch targets
when stock-only EXTRAARG instructions are removed. Unknown opcodes fail closed.
"""
from pathlib import Path
import hashlib,json,sys
ROOT=Path(__file__).resolve().parents[1]
DEPS=ROOT/'logs_research/pve_capture_0498247675/20261024_002437/live_capture_assessment/activation_followup/analysis_python_deps'
sys.path[:0]=[str(ROOT/'scripts'),str(DEPS)]
from lupa.lua54 import LuaRuntime
from inspect_grey_lua import Reader,OPNAMES
BASE=ROOT/'logs_research/pve_ui_timeline_skill_schema_0356083817_20261024/static'
CASES=[
 ('server_space_get_data','hexm__client__entities__server__space.json','main.20',
  'local G=...;return function(self,k) if G.space then return G.space:get_space_data(k) else local res=self.owner:get_engine_space_data() or {};return res:get(k) end end'),
 ('local_space_get_data','hexm__client__entities__local__space.json','main.49',
  'return function(self,key,default) local v=self._local_space_data:get(key);if not v then local avt=net:get_avatar();if avt then local d=avt:get_engine_space_data() or {};v=d:get(key,default) end end;return v end'),
 ('server_space_entity_getter','hexm__client__entities__server__space.json','main.30',
  'return function(self) return self.dungeon_entity end'),
]

def compare_words(stock,game,mapping):
    kept=[i for i,w in enumerate(stock) if OPNAMES[w&127]!='EXTRAARG']
    indices={old:new for new,old in enumerate(kept)};indices[len(stock)]=len(kept)
    issues=[]
    if len(kept)!=len(game):return [{'reason':'instruction_count'}]
    for new,old in enumerate(kept):
        a,b=stock[old],game[new];op=OPNAMES[a&127]
        if mapping.get(str(b&127))!=op:
            issues.append({'pc':new,'reason':'unverified_or_mismatched_opcode'});continue
        if op=='JMP':
            target=old+1+(a>>7)-16777215
            observed=new+1+(b>>7)-16777215
            if target not in indices or indices[target]!=observed:
                issues.append({'pc':new,'reason':'branch_target'})
        elif a>>7!=b>>7:issues.append({'pc':new,'reason':'operand_bits'})
    return issues


def verify():
    mapping=json.loads((ROOT/'logs_research/npc_settlement_chain_20261024/chain_hypothesis_verification.json').read_text(encoding='utf-8'))['verified_local_opcode_map']
    lua=LuaRuntime(encoding=None,register_eval=False,register_builtins=False)
    results=[]
    for name,file,path,source in CASES:
        evidence=BASE/file;root=json.loads(evidence.read_text(encoding='utf-8'))['chunk']
        game=next(c for c in root['protos'] if c['path']==path)
        synthetic=lua.execute(source.encode('utf-8'))
        stock=Reader(lua.eval(b'string.dump')(synthetic,False)).read()['chunk']
        constants_equal=[(type(x).__name__,x) for x in stock['constants']]==[(type(x).__name__,x) for x in game['constants']]
        issues=compare_words(stock['code'],game['code'],mapping)
        # Independently bind each closure to its root-level method name.
        binding=None
        for i,word in enumerate(root['code'][:-1]):
            if mapping.get(str(word&127))!='CLOSURE' or word>>15!=int(path.split('.')[-1]):continue
            nxt=root['code'][i+1]
            if mapping.get(str(nxt&127))=='SETFIELD' and (nxt>>24)&255==(word>>7)&255:
                binding=root['constants'][(nxt>>16)&255];break
        expected='get_space_data_entity' if name=='server_space_entity_getter' else 'get_space_data'
        results.append({'name':name,'source':str(evidence),'sha256':hashlib.sha256(evidence.read_bytes()).hexdigest(),
                        'function':path,'debug_lines':[game['line'],game['endline']],'synthetic_source':source,
                        'constants_equal':constants_equal,'operand_and_branch_issues':issues,'method_binding':binding,
                        'passed':constants_equal and not issues and binding==expected})
    return {'scope':'Static files only; stock-compiled handwritten hypotheses; no game process or game bytecode execution',
            'all_passed':all(x['passed'] for x in results),'cases':results,
            'finding':'get_space_data prefers local override, then native avatar engine-space-data; dungeon_entity is returned by get_space_data_entity, a different method',
            'native_engine_backing_layout_verified':False,'runtime_schema_verified':False,
            'prohibited_inference':'Missing own field is not proof of missing replicated/native property; do not guess offsets or invoke getters'}

if __name__=='__main__':
    result=verify();out=ROOT/'logs_research/pve_engine_space_chain_0356083817_20261024/chain_verification.json'
    out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'all_passed':result['all_passed'],'output':str(out),'cases':[{k:x[k] for k in ('name','passed','method_binding','operand_and_branch_issues')} for x in result['cases']]},ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['all_passed'] else 2)
