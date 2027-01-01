"""Exact runtime NPC getter body/manager metadata. Never call any function."""
from pathlib import Path
import hashlib, json, struct
import pve_npc_named_roots as names
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_cache as w
ROOT=Path(__file__).resolve().parents[1]
NPC=ROOT/'logs_research/npc_settlement_chain_20261024/hexm__client__entities__local__npc.json'
NPC_SHA='9ebc419a368a14b620be890dedd56e0944911c2f86e985555db3ac56c77a57c7'
CASES=(('get_server_entity',31,'local EntityManager=...; return function(self) return EntityManager.getentity(self:get_server_id()) end'),
       ('get_server_id',32,'return function(self) return self.server_entity_id or self.entity_id end'))

def verify_static_routes():
    from verify_pve_space_data_chain import compare_words,LuaRuntime,Reader
    raw=NPC.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=NPC_SHA:raise a.c.ProbeFailure('npc_server_route_evidence_hash')
    root=json.loads(raw)['chunk']
    mapping=json.loads((ROOT/'logs_research/npc_settlement_chain_20261024/chain_hypothesis_verification.json').read_text('utf-8'))['verified_local_opcode_map']
    lua=LuaRuntime(encoding=None,register_eval=False,register_builtins=False)
    result={}
    for method,idx,source in CASES:
        game=next(p for p in root['protos'] if p['path']==f'main.{idx}')
        stock=Reader(lua.eval(b'string.dump')(lua.execute(source.encode()),False)).read()['chunk']
        bindings=[]
        for pc,word in enumerate(root['code'][:-1]):
            nextword=root['code'][pc+1]
            if mapping.get(str(word&127))=='CLOSURE' and word>>15==idx and mapping.get(str(nextword&127))=='SETFIELD' and (nextword>>24)&255==(word>>7)&255:
                bindings.append(root['constants'][(nextword>>16)&255])
        constants=[(type(v).__name__,v) for v in game['constants']]==[(type(v).__name__,v)for v in stock['constants']]
        issues=compare_words(stock['code'],game['code'],mapping)
        if not constants or issues or bindings!=[method]:raise a.c.ProbeFailure('npc_server_route_static_unverified',detail=method)
        result[method]={'source':game['source'],'words':game['code'],'constants':game['constants'],'method_binding':bindings,'compiler_verified':True,'file_sha256':NPC_SHA}
    return result

def read_exact_body(s,method,spec):
    if method.get('tag')!=0x46:return {'status':'not_lua_closure_no_execution','type':method.get('type'),'tag':method.get('tag')}
    count=len(spec['words'])
    if not 1<=count<=32 or len(spec['constants'])>16:raise a.c.ProbeFailure('npc_method_static_bound')
    address=int(method['pointer'],16);closure=s.read(address,40)
    if closure[8]!=6:raise a.c.ProbeFailure('npc_method_closure_gc')
    proto=int.from_bytes(closure[32:40],'little');header=s.read(proto,72)
    if header[8]!=14:raise a.c.ProbeFailure('npc_method_prototype_gc')
    source=s.string(int.from_bytes(header[64:72],'little'))
    if source!=spec['source']:raise a.c.ProbeFailure('npc_method_source_changed')
    meta=int.from_bytes(header[48:56],'little');mh=s.read(meta,32)
    codeptr=int.from_bytes(mh[24:32],'little');constants=int.from_bytes(mh[16:24],'little')
    words=list(struct.unpack('<'+'I'*count,s.read(codeptr,count*4)))
    if words!=spec['words']:raise a.c.ProbeFailure('npc_method_words_changed')
    for idx,expected in enumerate(spec['constants']):
        value=w.scalar(s,a.c.lua.value(s.read(constants+idx*16,16)))
        if type(value)!=type(expected) or value!=expected:raise a.c.ProbeFailure('npc_method_constants_changed')
    if s.read(address,40)!=closure or s.read(proto,72)!=header or s.read(meta,32)!=mh:raise a.c.ProbeFailure('npc_method_changed_during_read')
    return {'status':'exact_static_body_matches_not_executed','source':source,'code_words':words,'constants':spec['constants'],'game_function_called':False}

def read_lua_source_only(s,method):
    """Only validated closure -> prototype -> source; no inferred code count."""
    if method.get('tag')!=0x46:return {'status':'not_lua_closure'}
    address=int(method['pointer'],16);cb=s.read(address,40)
    if cb[8]!=6:raise a.c.ProbeFailure('manager_lclosure_gc')
    proto=int.from_bytes(cb[32:40],'little');pb=s.read(proto,72)
    if pb[8]!=14:raise a.c.ProbeFailure('manager_proto_gc')
    sourceptr=int.from_bytes(pb[64:72],'little')
    source=s.string(sourceptr) if sourceptr else None
    if s.read(address,40)!=cb or s.read(proto,72)!=pb:raise a.c.ProbeFailure('manager_source_changed')
    return {'status':'source_metadata_only','source':source,'code_read':False,
            'metadata_count_interpreted':False,'game_function_called':False}

def read_manager_metadata(s,ctx,image_base,image_size,current_candidates=None,*,inspect_server_property_schema=False,inspect_server_property_dispatch=False,inspect_server_area_metadata=False):
    """Follow static require common.EntityManager -> EntityManager -> getentity."""
    seed=ctx['seed'];package=s.lookup(ctx['globals'],'package',seed)
    loaded=a.optional(s,package,'loaded',seed)
    module=a.optional(s,loaded,'common.EntityManager',seed)
    r={'source':'package.loaded[common.EntityManager].EntityManager.getentity','game_function_called':False,'manager_data_backing_verified':False,'status':'module_unavailable'}
    if not names.readable(module):return r
    manager=a.optional(s,module,'EntityManager',seed)
    r['manager_type']={'type':manager.get('type'),'tag':manager.get('tag')}
    if not names.readable(manager):return r
    method=a.optional(s,manager,'getentity',seed)
    r.update(status='method_metadata_only',method_type={'type':method.get('type'),'tag':method.get('tag')})
    if method.get('tag')==0x46:
        r['lua_source_metadata']=read_lua_source_only(s,method)
        if current_candidates is not None:
            spec=verify_manager_static()
            r['verified_runtime_body']=read_exact_body(s,method,spec)
            if r['verified_runtime_body']['status']=='exact_static_body_matches_not_executed':
                r['matched_server_npc_roots']=read_matched_server_npc_roots(s,manager,ctx,current_candidates, schema_image=(image_base,image_size) if inspect_server_property_schema else None, inspect_dispatch=inspect_server_property_dispatch, inspect_area=inspect_server_area_metadata)
    ptr=None
    if method.get('tag')==0x16:ptr=int(method['pointer'],16)
    elif method.get('tag')==0x66:
        closure=s.read(int(method['pointer'],16),40)
        if closure[8]!=0x26:raise a.c.ProbeFailure('manager_cclosure_gc')
        ptr=int.from_bytes(closure[32:40],'little')
    if ptr is not None:
        r['native_pointer_in_selected_image']=image_base<=ptr<image_base+image_size
        if r['native_pointer_in_selected_image']:r['native_function_rva']=hex(ptr-image_base)
    return r


MANAGER_FILE = ROOT/'logs_research/pve_npc_entity_manager_0356083817_20261025/static/engine__common__EntityManager.json'
MANAGER_SHA = 'b47dfc6c82e8235db1d45152ce22bd52ef9751476209b1200e9af24d6d58f95c'

def verify_manager_static():
    from verify_pve_space_data_chain import compare_words,LuaRuntime,Reader
    raw=MANAGER_FILE.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MANAGER_SHA:raise a.c.ProbeFailure('manager_static_hash')
    root=json.loads(raw)['chunk'];game=next(p for p in root['protos'] if p['path']=='main.1')
    source='local EntityManager=...;return function(eid) return EntityManager._entities:get(eid) end'
    lua=LuaRuntime(encoding=None,register_eval=False,register_builtins=False)
    stock=Reader(lua.eval(b'string.dump')(lua.execute(source.encode()),False)).read()['chunk']
    mapping=json.loads((ROOT/'logs_research/npc_settlement_chain_20261024/chain_hypothesis_verification.json').read_text('utf-8'))['verified_local_opcode_map']
    bindings=[]
    for pc,word in enumerate(root['code'][:-1]):
        n=root['code'][pc+1]
        if mapping.get(str(word&127))=='CLOSURE' and word>>15==1 and mapping.get(str(n&127))=='SETFIELD' and (n>>24)&255==(word>>7)&255:
            bindings.append(root['constants'][(n>>16)&255])
    if [(type(x).__name__,x)for x in stock['constants']]!=[(type(x).__name__,x)for x in game['constants']] or compare_words(stock['code'],game['code'],mapping) or bindings!=['getentity']:
        raise a.c.ProbeFailure('manager_static_route_unverified')
    return {'source':game['source'],'words':game['code'],'constants':game['constants'],
            'method_binding':bindings,'compiler_verified':True,'file_sha256':MANAGER_SHA}

def read_matched_server_npc_roots(s,manager,ctx,current_candidates,*,schema_image=None,inspect_dispatch=False,inspect_area=False):
    """Exact key lookup for already-scoped NPCs; never enumerate server registry."""
    if not isinstance(current_candidates,list) or len(current_candidates)>32:
        raise a.c.ProbeFailure('server_npc_candidate_bound')
    seed=ctx['seed'];registry=a.optional(s,manager,'_entities',seed)
    result={'source':'EntityManager._entities[verified_current_npc_server_id]',
            'registry_type':{'type':registry.get('type'),'tag':registry.get('tag')},
            'status':'server_registry_unresolved','records':[],
            'server_registry_enumerated':False,'runtime_schema_verified':False,
            'boss_identity_verified':False,'fight_link_verified':False}
    if not names.readable(registry):return result
    def field(obj,key):
        if not names.readable(obj):return {'type':'missing'}
        return a.optional(s,obj,key,seed)
    def desc(v):
        r={'type':v.get('type'),'tag':v.get('tag')}
        if v.get('type') in ('integer','number','boolean','string'):r['raw_value']=w.scalar(s,v)
        return r
    seen=set(); schema_cache={}
    for npc in current_candidates:
        meta=npc.get('class_descriptor_metadata',{})
        base=next((c for c in meta.get('chain',[]) if c['class_name']=='BaseNpc'),{})
        for key in ('get_server_id','get_server_entity'):
            verified=base.get('named_class_fields',{}).get(key,{}).get('verified_runtime_body',{})
            if verified.get('status')!='exact_static_body_matches_not_executed':raise a.c.ProbeFailure('npc_server_route_runtime_unverified')
        ids=meta.get('raw_server_identity_fields',{})
        server_id=ids.get('server_entity_id',{});entity_id=ids.get('entity_id',{})
        if server_id.get('type')=='string':selected=server_id.get('raw_value')
        elif server_id.get('type')=='nil' or (server_id.get('type')=='boolean' and server_id.get('raw_value') is False):
            selected=entity_id.get('raw_value') if entity_id.get('type')=='string' else None
        else:selected=None
        if not isinstance(selected,str) or not selected:
            result['records'].append({'local_npc_id':npc['entity_id'],'status':'server_id_not_verified'});continue
        if selected==ctx['entity_id'] or selected in seen:raise a.c.ProbeFailure('server_npc_id_duplicate_or_self')
        seen.add(selected)
        obj=field(registry,selected)
        row={'local_npc_id':npc['entity_id'],'server_id':selected,'object_type':desc(obj),'status':'server_own_key_unresolved'}
        if not names.readable(obj):result['records'].append(row);continue
        identity=field(obj,'id');row['id_field']=desc(identity)
        if identity.get('type')!='string' or w.scalar(s,identity)!=selected:
            raise a.c.ProbeFailure('server_npc_identity_mismatch')
        if obj.get('tag')==0x4c:
            row['server_property_class_metadata']=names.read_npc_class_descriptors(s,obj,seed,named_keys=('attr','combat','local_prop','get','prop_get'))
            if schema_image is not None:
                from pve_npc_property_schema import read_schema
                head=s.read(int(obj['pointer'],16),32)
                key=int.from_bytes(head[16:24],'little')
                if key not in schema_cache:
                    schema_cache[key]=read_schema(s,obj,seed,*schema_image,inspect_dispatch=inspect_dispatch)
                row['replicated_property_schema']=schema_cache[key]
                if inspect_area:
                    from pve_npc_property_schema import read_area_metadata
                    row['server_area_metadata']=read_area_metadata(s,obj,seed,*schema_image)
                if s.read(int(obj['pointer'],16),32)!=head:
                    raise a.c.ProbeFailure('server_npc_schema_class_changed')
        combat=field(obj,'combat');attr=field(obj,'attr');local_prop=field(obj,'local_prop');local_attr=field(local_prop,'attr')
        row.update(status='matching_server_npc_raw_candidates',identity_matches=True,
                   roots={'combat':desc(combat),'attr':desc(attr),'local_prop':desc(local_prop),'local_prop.attr':desc(local_attr)},
                   raw_fields={'attr.HP':desc(field(attr,'HP')),
                               'local_prop.attr.HP':desc(field(local_attr,'HP')),
                               'combat.in_battle':desc(field(combat,'in_battle')),
                               'combat.boss_fight_id':desc(field(combat,'boss_fight_id'))},
                   runtime_schema_verified=False,boss_identity_verified=False,fight_link_verified=False)
        result['records'].append(row)
    if a.optional(s,manager,'_entities',seed)!=registry:raise a.c.ProbeFailure('server_npc_registry_root_changed')
    result['status']='matched_keys_checked_only_not_boss_verified'
    return result
