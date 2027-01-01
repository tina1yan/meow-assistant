"""Exact named replicated-property schema metadata. Never evaluates a getter.

Only use on identity-matched current-scene server NPCs. Metadata is not a
live value, Boss classification, combat signal, or recording-readiness proof.
"""
import hashlib
from pathlib import Path
import pve_npc_named_roots as names
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_cache as w

SCHEMA_KEYS = ('__property_all__', '__property_flag__', '__property_index__', '_initProperty')
DISPATCH_KEYS = ('__getattr__', '__getitem__', '__index', 'area', 'prop')
PROPERTY_KEYS = ('attr', 'combat')
STATIC = Path(__file__).resolve().parents[1] / 'logs_research/pve_server_property_storage_0356083817_20261025/classutils/engine__common__classutils.json'
STATIC_SHA = 'b06e137e34893d04a25257935520d945e69b96c42619d9859b779b3438d53a4c'

def verify_static_evidence():
    if hashlib.sha256(STATIC.read_bytes()).hexdigest() != STATIC_SHA:
        raise a.c.ProbeFailure('npc_property_schema_evidence_changed')

def describe(s, value):
    result = {'type': value.get('type'), 'tag': value.get('tag')}
    if value.get('type') in ('integer', 'number', 'boolean', 'string'):
        result['raw_value'] = w.scalar(s, value)
    return result

def read_schema(s, obj, seed, image_base, image_size, *, inspect_dispatch=False):
    """Bounded class MRO and attr/combat schema keys; no schema enumeration."""
    if obj.get('tag') != 0x4c:
        raise a.c.ProbeFailure('npc_schema_not_instance')
    addr = int(obj['pointer'], 16)
    head = s.read(addr, 32)
    if head[8] != 12 or head[24] != 0x4b:
        raise a.c.ProbeFailure('npc_schema_instance_layout')
    klass = int.from_bytes(head[16:24], 'little')
    own_area = None
    if inspect_dispatch:
        own_area = describe(s, a.optional(s, obj, 'area', seed))
    seen = set(); chain = []
    for _ in range(12):
        if klass in seen:
            raise a.c.ProbeFailure('npc_schema_class_cycle')
        seen.add(klass)
        raw = s.read(klass, 160)
        if raw[8] != 11 or raw[64] != 0x5a:
            raise a.c.ProbeFailure('npc_schema_class_layout')
        row = {'class_name': w.scalar(s, a.c.lua.value(raw[24:40])), 'named_metadata': {}}
        for key in SCHEMA_KEYS + (DISPATCH_KEYS if inspect_dispatch else ()):
            value = s.map_lookup(int.from_bytes(raw[56:64], 'little'), key, seed)
            field = describe(s, value)
            if value.get('tag') == 0x16:
                ptr = int(value['pointer'], 16)
                field['native_pointer_in_selected_image'] = image_base <= ptr < image_base + image_size
                if field['native_pointer_in_selected_image']:
                    field['native_function_rva'] = hex(ptr - image_base)
            if inspect_dispatch and value.get('tag') == 0x66:
                closure=s.read(int(value['pointer'],16),40)
                if closure[8] != 0x26:
                    raise a.c.ProbeFailure('npc_schema_cclosure_gc')
                ptr=int.from_bytes(closure[32:40],'little')
                field['native_pointer_in_selected_image']=image_base <= ptr < image_base + image_size
                if field['native_pointer_in_selected_image']:
                    field['native_function_rva']=hex(ptr-image_base)
                field['closure_upvalues_followed']=False
            if key in ('__property_all__', '__property_flag__') and names.readable(value):
                field['named_properties'] = {k: describe(s, a.optional(s, value, k, seed)) for k in PROPERTY_KEYS}
            if key == '__property_index__':
                field['native_payload_followed'] = False
            row['named_metadata'][key] = field
        if s.read(klass, 160) != raw:
            raise a.c.ProbeFailure('npc_schema_class_changed')
        chain.append(row)
        base = a.c.lua.value(raw[40:56])
        if base['type'] == 'nil':
            break
        if base.get('tag') != 0x4b:
            raise a.c.ProbeFailure('npc_schema_base_type')
        klass = int(base['pointer'], 16)
    else:
        raise a.c.ProbeFailure('npc_schema_class_bound')
    if s.read(addr, 32) != head:
        raise a.c.ProbeFailure('npc_schema_instance_changed')
    return {'status': 'replicated_property_schema_only_not_live_values', 'chain': chain,
            'own_area_type': own_area,
            'metadata_enumerated': False, 'game_function_called': False,
            'native_payload_followed': False, 'runtime_schema_verified': False,
            'full_encounter_recording_ready': False}

ENTITY_STATIC=STATIC.parents[1]/'static/engine__common__Entity.json'
ENTITY_STATIC_SHA='b2a6789e3782dca2644f343e18da5ac7872a1926ccca649e1d0872afe3044d36'
def verify_entity_property_route():
    """Compiler proof of area:prop(), not authorization to execute either getter."""
    import json
    from verify_pve_space_data_chain import compare_words, LuaRuntime, Reader
    raw=ENTITY_STATIC.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=ENTITY_STATIC_SHA:
        raise a.c.ProbeFailure('entity_property_route_hash')
    game=next(c for c in json.loads(raw)['chunk']['protos'] if c['path']=='main.6')
    source='return function(self,bdict) self:_initComponents(bdict);self.area:prop():_initProperty(bdict);self:on_property_ready();self:_postComponents(bdict) end'
    lua=LuaRuntime(encoding=None,register_eval=False,register_builtins=False)
    stock=Reader(lua.eval(b'string.dump')(lua.execute(source.encode()),False)).read()['chunk']
    mapping=json.loads((STATIC.parents[2]/'npc_settlement_chain_20261024/chain_hypothesis_verification.json').read_text('utf-8'))['verified_local_opcode_map']
    if stock['constants']!=game['constants'] or compare_words(stock['code'],game['code'],mapping):
        raise a.c.ProbeFailure('entity_property_route_unverified')
    return {'compiler_verified':True,'source':game['source'],'words':game['code'],
            'constants':game['constants'],'game_function_called':False,'native_backing_verified':False}

AREA_KEYS = ('prop', 'get_owner', 'attr', 'combat', '__property_index__')
def read_area_metadata(s, obj, seed, image_base, image_size):
    """One exact own area instance, named own/class fields only. No calls."""
    area=a.optional(s,obj,'area',seed)
    result={'status':'area_unavailable','area_type':describe(s,area),
            'game_function_called':False,'native_payload_followed':False,
            'runtime_schema_verified':False,'full_encounter_recording_ready':False}
    if area.get('tag')!=0x4c:return result
    def desc(v):
        r=describe(s,v)
        ptr=None
        if v.get('tag')==0x16:ptr=int(v['pointer'],16)
        elif v.get('tag')==0x66:
            raw=s.read(int(v['pointer'],16),40)
            if raw[8]!=0x26:raise a.c.ProbeFailure('area_method_cclosure_gc')
            ptr=int.from_bytes(raw[32:40],'little')
            r['closure_upvalues_followed']=False
        if ptr is not None:
            r['native_pointer_in_selected_image']=image_base<=ptr<image_base+image_size
            if r['native_pointer_in_selected_image']:r['native_function_rva']=hex(ptr-image_base)
        return r
    result['own_fields']={k:desc(a.optional(s,area,k,seed)) for k in AREA_KEYS}
    address=int(area['pointer'],16);head=s.read(address,32)
    if head[8]!=12 or head[24]!=0x4b:raise a.c.ProbeFailure('npc_area_instance_layout')
    klass=int.from_bytes(head[16:24],'little');seen=set();chain=[]
    for _ in range(12):
        if klass in seen:raise a.c.ProbeFailure('npc_area_class_cycle')
        seen.add(klass);raw=s.read(klass,160)
        if raw[8]!=11 or raw[64]!=0x5a:raise a.c.ProbeFailure('npc_area_class_layout')
        chain.append({'class_name':w.scalar(s,a.c.lua.value(raw[24:40])),
                      'named_fields':{k:desc(s.map_lookup(int.from_bytes(raw[56:64],'little'),k,seed)) for k in AREA_KEYS}})
        if s.read(klass,160)!=raw:raise a.c.ProbeFailure('npc_area_class_changed')
        base=a.c.lua.value(raw[40:56])
        if base['type']=='nil':break
        if base.get('tag')!=0x4b:raise a.c.ProbeFailure('npc_area_base_type')
        klass=int(base['pointer'],16)
    else:raise a.c.ProbeFailure('npc_area_class_bound')
    if s.read(address,32)!=head or a.optional(s,obj,'area',seed)!=area:raise a.c.ProbeFailure('npc_area_changed')
    result.update(status='exact_area_metadata_not_live_values',chain=chain)
    return result

def read_area_prop_code(s, manager_metadata, image_base, pe):
    """One 512-byte executable window at the live-verified area.prop binding."""
    rows=manager_metadata.get('matched_server_npc_roots',{}).get('records',[])
    if not rows:raise a.c.ProbeFailure('area_prop_no_current_npcs')
    refs=[]
    for row in rows:
        if row.get('identity_matches') is not True:raise a.c.ProbeFailure('area_prop_identity')
        area=row.get('server_area_metadata',{})
        cls=next((c for c in area.get('chain',[]) if c['class_name']=='area'),{})
        method=cls.get('named_fields',{}).get('prop',{})
        if method.get('tag')!=0x66 or method.get('native_pointer_in_selected_image') is not True:
            raise a.c.ProbeFailure('area_prop_native_method_unverified')
        refs.append(method.get('native_function_rva'))
    if set(refs)!={'0x1d9fa20'}:raise a.c.ProbeFailure('area_prop_binding_changed')
    rva=0x1d9fa20;size=512
    section=next((sec for sec in pe.sections if sec['rva']<=rva and rva+size<=sec['rva']+sec['virtual_size']),None)
    if section is None or not section['flags']&0x20000000:raise a.c.ProbeFailure('area_prop_code_not_executable')
    from sample_readonly_lua_exports import make_decoder
    raw=s.read(image_base+rva,size)
    return {'status':'one_exact_native_binding_disassembled_not_executed',
            'rva':hex(rva),'bytes':size,'sha256':hashlib.sha256(raw).hexdigest(),
            'analysis':make_decoder()(raw,image_base+rva,image_base),
            'game_function_called':False,'native_property_backing_verified':False}

def read_area_prop_followup_code(s,binding,image_base,pe):
    """Two exact direct calls in freshly verified area.prop; never execute."""
    if binding.get('sha256')!='53337c67e7eb4581d784f6cd21086ad32a609f0c6d66e833de40272052c04c7e':
        raise a.c.ProbeFailure('area_prop_wrapper_changed')
    from sample_readonly_lua_exports import make_decoder
    decoder=make_decoder();result=[]
    branches=binding.get('analysis',{}).get('direct_branches_not_followed',[])
    for source,rva,label in ((0x1d9fa3c,0x1d966b0,'area_argument_adapter'),(0x1d9fa6a,0x4e70160,'closure_userdata_adapter')):
        if not any(int(b['from_rva'],16)==source and b['kind']=='call' and int(b['target_rva'],16)==rva for b in branches):
            raise a.c.ProbeFailure('area_prop_direct_call_unverified')
        size=512
        sec=next((v for v in pe.sections if v['rva']<=rva and rva+size<=v['rva']+v['virtual_size']),None)
        if sec is None or not sec['flags']&0x20000000:raise a.c.ProbeFailure('area_prop_followup_not_code')
        raw=s.read(image_base+rva,size)
        result.append({'label':label,'rva':hex(rva),'bytes':size,'sha256':hashlib.sha256(raw).hexdigest(),
                       'analysis':decoder(raw,image_base+rva,image_base)})
    return {'status':'two_exact_direct_calls_disassembled_not_executed','samples':result,
            'game_function_called':False,'native_property_backing_verified':False}

def read_area_adapter_leaf_code(s,followup,image_base,pe):
    """Three evidenced direct-call windows; no heap/payload reads or calls."""
    from sample_readonly_lua_exports import make_decoder
    decoder=make_decoder();result=[]
    specs=(('closure_userdata_adapter','45dc9ea6c58e7079ddcc83e85a6e186b5c5259c8ac59b89f9e46e9b3bdb13008',0x4e70164,0x4e74280,512,'index_to_value'),
           ('area_argument_adapter','61d50ddd5da9aeaf4b13447f776f64bbf40721d37743c03ef1357d53f01da65b',0x1d966c4,0x4e77500,256,'argument_to_value'),
           ('area_argument_adapter','61d50ddd5da9aeaf4b13447f776f64bbf40721d37743c03ef1357d53f01da65b',0x1d966db,0x4e77be0,256,'argument_to_native_payload'))
    for parent,digest,source,rva,size,label in specs:
        row=next((r for r in followup.get('samples',[]) if r.get('label')==parent),{})
        if row.get('sha256')!=digest:raise a.c.ProbeFailure('area_adapter_leaf_parent_changed')
        if not any(int(b['from_rva'],16)==source and b['kind']=='call' and int(b['target_rva'],16)==rva for b in row.get('analysis',{}).get('direct_branches_not_followed',[])):
            raise a.c.ProbeFailure('area_adapter_leaf_edge_unverified')
        sec=next((v for v in pe.sections if v['rva']<=rva and rva+size<=v['rva']+v['virtual_size']),None)
        if sec is None or not sec['flags']&0x20000000:raise a.c.ProbeFailure('area_adapter_leaf_not_executable')
        raw=s.read(image_base+rva,size)
        result.append({'label':label,'rva':hex(rva),'bytes':size,'sha256':hashlib.sha256(raw).hexdigest(),'analysis':decoder(raw,image_base+rva,image_base)})
    return {'status':'three_exact_adapter_leaves_disassembled_not_executed','samples':result,'game_function_called':False}

def read_area_native_binding(s,ctx,manager_metadata,leaves,image_base,pe):
    """First matched current NPC only: evidenced area payload and prop closure."""
    expected={'argument_to_native_payload':'cd43532e272091120be4b249075f6a43bf483a1396d8e41a579a4b689406d621',
              'index_to_value':'ce20a45da0c0e077dfa96e2b4b3c960c5eb0331e9811195bc5d55eac252c8806'}
    for label,digest in expected.items():
        if next((v.get('sha256') for v in leaves.get('samples',[]) if v.get('label')==label),None)!=digest:
            raise a.c.ProbeFailure('area_native_adapter_changed')
    rows=manager_metadata.get('matched_server_npc_roots',{}).get('records',[])
    if not rows or rows[0].get('identity_matches') is not True:raise a.c.ProbeFailure('area_native_no_verified_npc')
    selected=rows[0]['server_id'];seed=ctx['seed']
    package=s.lookup(ctx['globals'],'package',seed);loaded=a.optional(s,package,'loaded',seed)
    module=a.optional(s,loaded,'common.EntityManager',seed);manager=a.optional(s,module,'EntityManager',seed)
    registry=a.optional(s,manager,'_entities',seed);obj=a.optional(s,registry,selected,seed)
    if w.scalar(s,a.optional(s,obj,'id',seed))!=selected:raise a.c.ProbeFailure('area_native_identity_changed')
    area=a.optional(s,obj,'area',seed)
    if area.get('tag')!=0x4c:raise a.c.ProbeFailure('area_native_instance_type')
    addr=int(area['pointer'],16);head=s.read(addr,64)
    if head[8]!=12 or head[24]!=0x4b:raise a.c.ProbeFailure('area_native_instance_layout')
    length=int.from_bytes(head[48:56],'little')
    if not 16<=length<=4096:raise a.c.ProbeFailure('area_native_payload_bound')
    native=s.read(addr+64,16)
    type_word=s.read(image_base+0x58fd7b0,2)
    if native[:2]!=type_word or not int.from_bytes(native[8:16],'little'):
        raise a.c.ProbeFailure('area_native_type_header')
    klass=int.from_bytes(head[16:24],'little');kb=s.read(klass,72)
    if kb[8]!=11 or kb[64]!=0x5a:raise a.c.ProbeFailure('area_native_class_layout')
    method=s.map_lookup(int.from_bytes(kb[56:64],'little'),'prop',seed)
    if method.get('tag')!=0x66:raise a.c.ProbeFailure('area_native_prop_closure')
    closure=s.read(int(method['pointer'],16),56)
    if closure[8]!=0x26 or not 1<=closure[16]<=8 or int.from_bytes(closure[32:40],'little')!=image_base+0x1d9fa20:
        raise a.c.ProbeFailure('area_native_prop_closure_layout')
    up=a.c.lua.value(closure[40:56])
    if up.get('tag')!=2:raise a.c.ProbeFailure('area_native_expected_verified_lightuserdata')
    payload=int(up['pointer'],16);descriptor_rva=payload-image_base
    descriptor_section=next((v for v in pe.sections if v['rva']<=descriptor_rva and descriptor_rva+16<=v['rva']+v['virtual_size']),None)
    if descriptor_section is None or not descriptor_section['flags']&0x40000000:
        raise a.c.ProbeFailure('area_native_descriptor_outside_selected_image')
    data=s.read(payload,16)
    callback=int.from_bytes(data[8:16],'little');rva=callback-image_base
    sec=next((v for v in pe.sections if v['rva']<=rva and rva+512<=v['rva']+v['virtual_size']),None)
    if sec is None or not sec['flags']&0x20000000:raise a.c.ProbeFailure('area_native_callback_not_code')
    from sample_readonly_lua_exports import make_decoder
    code=s.read(callback,512)
    if s.read(addr,64)!=head or s.read(int(method['pointer'],16),56)!=closure or s.read(payload,16)!=data:
        raise a.c.ProbeFailure('area_native_binding_changed_during_read')
    return {'status':'one_verified_npc_native_binding_only_not_live_properties','server_id':selected,
            'area_payload_length':length,'area_native_type_header_matches':True,
            'native_area_pointer_nonzero':True,'closure_upvalue_count':closure[16],
            'callback_descriptor_in_selected_image':True,'callback_descriptor_rva':hex(descriptor_rva),
            'callback_upvalue_type':'lightuserdata','callback_rva':hex(rva),
            'callback_code':{'rva':hex(rva),'bytes':512,'sha256':hashlib.sha256(code).hexdigest(),
                             'analysis':make_decoder()(code,callback,image_base)},
            'game_function_called':False,'runtime_schema_verified':False,'full_encounter_recording_ready':False}

def read_area_prop_upvalue_type(s,ctx,manager_metadata,image_base):
    """Narrow metadata-only diagnostic after unsupported closure value type.
    Never read native area payload, callback payload or callback code.
    """
    rows=manager_metadata.get('matched_server_npc_roots',{}).get('records',[])
    if not rows or rows[0].get('identity_matches') is not True:raise a.c.ProbeFailure('prop_upvalue_no_verified_npc')
    selected=rows[0]['server_id'];seed=ctx['seed']
    package=s.lookup(ctx['globals'],'package',seed);loaded=a.optional(s,package,'loaded',seed)
    manager=a.optional(s,a.optional(s,loaded,'common.EntityManager',seed),'EntityManager',seed)
    registry=a.optional(s,manager,'_entities',seed);obj=a.optional(s,registry,selected,seed)
    if w.scalar(s,a.optional(s,obj,'id',seed))!=selected:raise a.c.ProbeFailure('prop_upvalue_identity_changed')
    area=a.optional(s,obj,'area',seed)
    if area.get('tag')!=0x4c:raise a.c.ProbeFailure('prop_upvalue_area_type')
    address=int(area['pointer'],16);head=s.read(address,32)
    if head[8]!=12 or head[24]!=0x4b:raise a.c.ProbeFailure('prop_upvalue_instance_layout')
    klass=int.from_bytes(head[16:24],'little');raw=s.read(klass,72)
    if raw[8]!=11 or raw[64]!=0x5a:raise a.c.ProbeFailure('prop_upvalue_class_layout')
    method=s.map_lookup(int.from_bytes(raw[56:64],'little'),'prop',seed)
    if method.get('tag')!=0x66:raise a.c.ProbeFailure('prop_upvalue_closure_type')
    cb=s.read(int(method['pointer'],16),56)
    if cb[8]!=0x26 or not 1<=cb[16]<=8 or int.from_bytes(cb[32:40],'little')!=image_base+0x1d9fa20:
        raise a.c.ProbeFailure('prop_upvalue_closure_layout')
    value=a.c.lua.value(cb[40:56])
    if s.read(int(method['pointer'],16),56)!=cb or s.read(address,32)!=head:
        raise a.c.ProbeFailure('prop_upvalue_metadata_changed')
    return {'status':'first_prop_upvalue_type_only_no_dereference','server_id':selected,
            'closure_upvalue_count':cb[16],'upvalue':describe(s,value),
            'native_payload_followed':False,'game_function_called':False,'full_encounter_recording_ready':False}

def read_area_property_roots(s,ctx,manager_metadata,binding,image_base,image_size,*,gc_object_proof=None,inspect_map_native=False,map_dispatch_proof=None,hash_code_proof=None,inspect_bucket_keys=False,read_verified_values=False,inspect_nested_values=False):
    """First scoped NPC area.prop native pointer path, derived from exact body."""
    if binding.get('callback_rva')!='0x20c45a0' or binding.get('callback_code',{}).get('sha256')!='762bd6e2039a2cbdba9a99bbe8525c7f08da204bceaff69fab8f091db8683134':
        raise a.c.ProbeFailure('area_property_callback_changed')
    selected=binding['server_id'];rows=manager_metadata.get('matched_server_npc_roots',{}).get('records',[])
    if not any(r.get('server_id')==selected and r.get('identity_matches') is True for r in rows):raise a.c.ProbeFailure('area_property_identity_unverified')
    seed=ctx['seed'];package=s.lookup(ctx['globals'],'package',seed);loaded=a.optional(s,package,'loaded',seed)
    manager=a.optional(s,a.optional(s,loaded,'common.EntityManager',seed),'EntityManager',seed)
    registry=a.optional(s,manager,'_entities',seed);obj=a.optional(s,registry,selected,seed)
    if w.scalar(s,a.optional(s,obj,'id',seed))!=selected:raise a.c.ProbeFailure('area_property_identity_changed')
    area=a.optional(s,obj,'area',seed)
    if area.get('tag')!=0x4c:raise a.c.ProbeFailure('area_property_area_type')
    address=int(area['pointer'],16);header=s.read(address,64)
    if header[8]!=12 or header[24]!=0x4b or not 16<=int.from_bytes(header[48:56],'little')<=4096:
        raise a.c.ProbeFailure('area_property_area_layout')
    native=s.read(address+64,16)
    if native[:2]!=s.read(image_base+0x58fd7b0,2):raise a.c.ProbeFailure('area_property_native_type')
    native_pointer=int.from_bytes(native[8:16],'little');impl_bytes=s.read(native_pointer+16,8)
    impl=int.from_bytes(impl_bytes,'little');prop_bytes=s.read(impl+0x230,8);prop_ptr=int.from_bytes(prop_bytes,'little')
    if not prop_ptr:return {'status':'area_property_not_initialized','server_id':selected,'full_encounter_recording_ready':False}
    tv=s.read(prop_ptr,16)
    if gc_object_proof is None:
        prop=a.c.lua.value(tv)
    else:
        proof=next((v for v in gc_object_proof.get('samples',[]) if v.get('label')=='argument_to_value'),{})
        if proof.get('sha256')!='8cee508a53f2f752c0b1ac4b1a0e86a313d249e93195fb88aa67381226bc6470':
            raise a.c.ProbeFailure('area_property_gc_push_proof_changed')
        # Verified 4e775a0 pushes the GC object pointer itself, ORing its GC tag with0x40.
        # Therefore implementation+0x230 is NOT a pointer to a TValue.
        if tv[8]!=12:raise a.c.ProbeFailure('area_property_gc_object_not_instance')
        prop={'type':'unknown','tag':0x4c,'pointer':hex(prop_ptr)}
    result={'status':'area_property_value_type_only','server_id':selected,'property_type':describe(s,prop),
            'game_function_called':False,'full_encounter_recording_ready':False,'runtime_schema_verified':False}
    if prop.get('tag')==0x4c:
        if inspect_map_native:
            result['map_native_metadata']=read_map_native_metadata(s,prop,seed,image_base,image_size)
            if map_dispatch_proof is not None:
                result['map_native_backing']=read_map_native_backing(s,prop,result['map_native_metadata'],map_dispatch_proof,image_base,image_size)
                if hash_code_proof is not None:
                    result['map_native_header']=read_map_native_header(s,prop,seed,image_base,image_size,inspect_bucket_keys=inspect_bucket_keys,read_verified_values=read_verified_values,inspect_nested_values=inspect_nested_values)
        else:
            result['class_schema']=read_schema(s,prop,seed,image_base,image_size,inspect_dispatch=True)
        roots={k:a.optional(s,prop,k,seed) for k in ('attr','combat')}
        result['roots']={k:describe(s,v) for k,v in roots.items()}
        def field(parent,key):return a.optional(s,parent,key,seed) if names.readable(parent) else {'type':'missing'}
        result['raw_fields']={'attr.HP':describe(s,field(roots['attr'],'HP')),
                              'combat.in_battle':describe(s,field(roots['combat'],'in_battle')),
                              'combat.boss_fight_id':describe(s,field(roots['combat'],'boss_fight_id'))}
        result['status']='area_property_instance_named_roots_only'
    if s.read(address,64)!=header or s.read(address+64,16)!=native or s.read(native_pointer+16,8)!=impl_bytes or s.read(impl+0x230,8)!=prop_bytes or s.read(prop_ptr,16)!=tv:
        raise a.c.ProbeFailure('area_property_path_changed')
    if a.optional(s,obj,'area',seed)!=area:raise a.c.ProbeFailure('area_property_owner_changed')
    return result

def read_map_native_metadata(s,prop,seed,image_base,image_size):
    """Named area_map.get native closure and exact wrapper/callback windows."""
    address=int(prop['pointer'],16);head=s.read(address,32)
    if prop.get('tag')!=0x4c or head[8]!=12 or head[24]!=0x4b:
        raise a.c.ProbeFailure('area_map_metadata_instance')
    klass=int.from_bytes(head[16:24],'little');seen=set();result={'chain':[],'game_function_called':False,
        'native_payload_followed':False,'runtime_schema_verified':False,'full_encounter_recording_ready':False}
    for _ in range(8):
        if klass in seen:raise a.c.ProbeFailure('area_map_metadata_cycle')
        seen.add(klass);raw=s.read(klass,72)
        if raw[8]!=11 or raw[64]!=0x5a:raise a.c.ProbeFailure('area_map_metadata_class')
        name=w.scalar(s,a.c.lua.value(raw[24:40]));fields={}
        for key in ('get','__getitem__','__property_index__'):
            value=s.map_lookup(int.from_bytes(raw[56:64],'little'),key,seed);row=describe(s,value)
            if key=='get' and name=='area_map' and value.get('tag')==0x66:
                closure=s.read(int(value['pointer'],16),56)
                rva=int.from_bytes(closure[32:40],'little')-image_base
                if closure[8]!=0x26 or closure[16]!=1 or rva!=0x1d9fc30:
                    raise a.c.ProbeFailure('area_map_get_binding_changed')
                up=a.c.lua.value(closure[40:56]);row['first_upvalue_type']=describe(s,up)
                wrapper=s.read(image_base+rva,256)
                from sample_readonly_lua_exports import make_decoder
                dec=make_decoder();analysis=dec(wrapper,image_base+rva,image_base)
                ins=analysis['instructions']
                if not any(r['mnemonic']=='mov' and r['operands']=='edx, 0xfff0b9d7' for r in ins) or not any(r['mnemonic']=='call' and r['operands']=='0x144e70160' for r in ins):
                    raise a.c.ProbeFailure('area_map_get_wrapper_unverified')
                row.update(wrapper={'rva':hex(rva),'bytes':256,'sha256':hashlib.sha256(wrapper).hexdigest(),'analysis':analysis})
                if up.get('tag')!=2:raise a.c.ProbeFailure('area_map_get_not_lightuserdata')
                desc=int(up['pointer'],16)
                if not image_base<=desc<=image_base+image_size-16:raise a.c.ProbeFailure('area_map_get_descriptor_outside_image')
                data=s.read(desc,16);callback=int.from_bytes(data[8:16],'little')
                if not image_base<=callback<=image_base+image_size-512:raise a.c.ProbeFailure('area_map_get_callback_outside_image')
                code=s.read(callback,512)
                row['callback_code']={'rva':hex(callback-image_base),'bytes':512,'sha256':hashlib.sha256(code).hexdigest(),'analysis':dec(code,callback,image_base)}
                if s.read(int(value['pointer'],16),56)!=closure or s.read(desc,16)!=data:
                    raise a.c.ProbeFailure('area_map_get_binding_unstable')
            fields[key]=row
        result['chain'].append({'class_name':name,'named_fields':fields})
        if s.read(klass,72)!=raw:raise a.c.ProbeFailure('area_map_class_changed')
        base=a.c.lua.value(raw[40:56])
        if base['type']=='nil':break
        if base.get('tag')!=0x4b:raise a.c.ProbeFailure('area_map_base_type')
        klass=int(base['pointer'],16)
    else:raise a.c.ProbeFailure('area_map_class_bound')
    if s.read(address,32)!=head:raise a.c.ProbeFailure('area_map_instance_changed')
    return result

def read_area_map_lookup_code(s,roots,image_base,pe):
    """One exact get callback direct-call target and key adapter."""
    chain=roots.get('map_native_metadata',{}).get('chain',[])
    get=next((c.get('named_fields',{}).get('get',{}) for c in chain if c.get('class_name')=='area_map'),{})
    cb=get.get('callback_code',{})
    if cb.get('sha256')!='f2d201a9a5e23a658c299fdf1043513e225969e302d39615c54a816152ee7763':
        raise a.c.ProbeFailure('area_map_lookup_callback_changed')
    branches=cb.get('analysis',{}).get('direct_branches_not_followed',[])
    from sample_readonly_lua_exports import make_decoder
    dec=make_decoder();result=[]
    for source,rva,size,label in ((0x20c0b23,0x20c1db0,1024,'native_property_lookup'),(0x20c0b06,0x1d9b250,512,'native_property_key_adapter')):
        if not any(int(v['from_rva'],16)==source and v['kind']=='call' and int(v['target_rva'],16)==rva for v in branches):raise a.c.ProbeFailure('area_map_lookup_edge')
        sec=next((v for v in pe.sections if v['rva']<=rva and rva+size<=v['rva']+v['virtual_size']),None)
        if sec is None or not sec['flags']&0x20000000:raise a.c.ProbeFailure('area_map_lookup_not_code')
        raw=s.read(image_base+rva,size)
        result.append({'label':label,'rva':hex(rva),'bytes':size,'sha256':hashlib.sha256(raw).hexdigest(),'analysis':dec(raw,image_base+rva,image_base)})
    return {'status':'two_exact_property_lookup_functions_not_executed','samples':result,'game_function_called':False}

def read_map_native_backing(s,prop,metadata,proof,image_base,image_size):
    """Exact native map backing pointers/vtable slots evidenced by get callback."""
    for label,digest in (('native_property_lookup','df26ac52263ddeffa37752933a8007402b055c39ae14e32fc2dbad1736c6f5f7'),):
        if next((v.get('sha256') for v in proof.get('samples',[]) if v.get('label')==label),None)!=digest:
            raise a.c.ProbeFailure('map_backing_lookup_proof_changed')
    get=next((v['named_fields'].get('get',{}) for v in metadata.get('chain',[]) if v['class_name']=='area_map'),{})
    if get.get('wrapper',{}).get('sha256')!='cd11eadc9f88d97500f03e52629989948bfb8a59c0941237a7f9eeb38ddc7ba9':
        raise a.c.ProbeFailure('map_backing_wrapper_changed')
    if get.get('callback_code',{}).get('sha256')!='f2d201a9a5e23a658c299fdf1043513e225969e302d39615c54a816152ee7763':
        raise a.c.ProbeFailure('map_backing_callback_changed')
    address=int(prop['pointer'],16);head=s.read(address,64)
    if head[8]!=12 or not 16<=int.from_bytes(head[48:56],'little')<=4096:raise a.c.ProbeFailure('map_backing_instance_layout')
    payload=s.read(address+64,16)
    if payload[:2]!=s.read(image_base+0x58fcdfc,2):raise a.c.ProbeFailure('map_backing_native_type')
    native=int.from_bytes(payload[8:16],'little');state_bytes=s.read(native+0x20,8);state=int.from_bytes(state_bytes,'little')
    raw=s.read(state+0x10,16);fallback=int.from_bytes(raw[:8],'little');override=int.from_bytes(raw[8:16],'little')
    result={'status':'native_map_dispatch_metadata_only','fallback_present':bool(fallback),'override_present':bool(override),
            'game_function_called':False,'runtime_schema_verified':False,'full_encounter_recording_ready':False,'slots':[]}
    from sample_readonly_lua_exports import make_decoder
    dec=make_decoder()
    for ptr,offset,label in ((fallback,0xe8,'fallback_named_property_lookup'),(override,0xd8,'override_property_value')):
        if not ptr:continue
        vtable_bytes=s.read(ptr,8);vtable=int.from_bytes(vtable_bytes,'little')
        if not image_base<=vtable<=image_base+image_size-offset-8:raise a.c.ProbeFailure('map_backing_vtable_outside_image')
        target_bytes=s.read(vtable+offset,8);target=int.from_bytes(target_bytes,'little')
        if not image_base<=target<=image_base+image_size-1024:raise a.c.ProbeFailure('map_backing_slot_outside_image')
        code=s.read(target,1024)
        result['slots'].append({'label':label,'slot':hex(offset),'rva':hex(target-image_base),'bytes':1024,
                                'sha256':hashlib.sha256(code).hexdigest(),'analysis':dec(code,target,image_base)})
        if s.read(ptr,8)!=vtable_bytes or s.read(vtable+offset,8)!=target_bytes:raise a.c.ProbeFailure('map_backing_slot_changed')
    if s.read(address,64)!=head or s.read(address+64,16)!=payload or s.read(native+0x20,8)!=state_bytes or s.read(state+0x10,16)!=raw:
        raise a.c.ProbeFailure('map_backing_path_changed')
    return result

def read_map_index_code(s,roots,lookup,image_base,pe):
    """Exact named-property tree lookup and override validation direct calls."""
    parent=next((v for v in lookup.get('samples',[]) if v.get('label')=='native_property_lookup'),{})
    slots=roots.get('map_native_backing',{}).get('slots',[])
    override=next((v for v in slots if v.get('label')=='override_property_value'),{})
    specs=((parent,'df26ac52263ddeffa37752933a8007402b055c39ae14e32fc2dbad1736c6f5f7',0x20c1dfc,0x20b0830,768,'named_property_index_lookup'),
           (override,'170b1082e41594244df59e1599b5768d3280947ba554f2f8dc83959067e0375c',0x2ff2ab8,0x2ff1870,256,'property_index_validity'))
    from sample_readonly_lua_exports import make_decoder
    dec=make_decoder();result=[]
    for source,digest,call,rva,size,label in specs:
        if source.get('sha256')!=digest or not any(int(v['from_rva'],16)==call and v['kind']=='call' and int(v['target_rva'],16)==rva for v in source.get('analysis',{}).get('direct_branches_not_followed',[])):
            raise a.c.ProbeFailure('map_index_code_edge_unverified')
        sec=next((v for v in pe.sections if v['rva']<=rva and rva+size<=v['rva']+v['virtual_size']),None)
        if sec is None or not sec['flags']&0x20000000:raise a.c.ProbeFailure('map_index_code_not_executable')
        raw=s.read(image_base+rva,size)
        result.append({'label':label,'rva':hex(rva),'bytes':size,'sha256':hashlib.sha256(raw).hexdigest(),'analysis':dec(raw,image_base+rva,image_base)})
    return {'status':'two_exact_index_functions_disassembled_not_executed','samples':result,'game_function_called':False}

def read_map_native_header(s,prop,seed,image_base,image_size,*,inspect_bucket_keys=False,read_verified_values=False,inspect_nested_values=False):
    """Exact map state headers only; no bucket/node enumeration."""
    addr=int(prop['pointer'],16);head=s.read(addr,64);native=s.read(addr+64,16)
    if head[8]!=12 or native[:2]!=s.read(image_base+0x58fcdfc,2):raise a.c.ProbeFailure('map_header_type')
    obj=int.from_bytes(native[8:16],'little');state_ptr=s.read(obj+0x20,8);state=int.from_bytes(state_ptr,'little')
    members=s.read(state+0x10,16);base=int.from_bytes(members[:8],'little');override=int.from_bytes(members[8:16],'little')
    row={'status':'native_map_header_metadata_only','bucket_nodes_read':False,'game_function_called':False,'full_encounter_recording_ready':False}
    if override:
        schema_ptr=s.read(override+0x10,8);schema=int.from_bytes(schema_ptr,'little')
        if schema:
            h=s.read(schema,56);row['schema_map_header_qwords']=[hex(int.from_bytes(h[i:i+8],'little')) for i in range(0,56,8)]
            if inspect_bucket_keys:
                row['selected_key_buckets']=read_selected_property_buckets(s,schema,h,seed,image_base,image_size)
                row['bucket_nodes_read']=True
                if read_verified_values:
                    row['named_live_properties']=read_native_named_properties(s,override,schema,h,seed,image_base,image_size,('attr','combat'))
                    if inspect_nested_values:
                        row['nested_live_properties']=read_nested_native_properties(s,row['named_live_properties'],seed,image_base,image_size)
                    for value in row['named_live_properties']:value.pop('_scoped_gc_object',None)
            if s.read(schema,56)!=h:raise a.c.ProbeFailure('schema_map_header_changed')
    if base:
        h=s.read(base+0x10,56);row['fallback_map_header_qwords']=[hex(int.from_bytes(h[i:i+8],'little')) for i in range(0,56,8)]
        if s.read(base+0x10,56)!=h:raise a.c.ProbeFailure('fallback_map_header_changed')
    if s.read(addr,64)!=head or s.read(addr+64,16)!=native or s.read(obj+0x20,8)!=state_ptr or s.read(state+0x10,16)!=members:
        raise a.c.ProbeFailure('map_header_path_changed')
    return row

def read_property_key_hash_code(s,lookup,image_base,pe):
    parent=next((v for v in lookup.get('samples',[]) if v.get('label')=='native_property_key_adapter'),{})
    if parent.get('sha256')!='f6c63e9e9d03eb5675e8eb0aea35d3f6b7240615fd4c2ff49f5551f2c757a747':
        raise a.c.ProbeFailure('property_hash_parent_changed')
    if not any(int(v['from_rva'],16)==0x1d9b2f9 and v['kind']=='call' and int(v['target_rva'],16)==0x4e78140 for v in parent['analysis']['direct_branches_not_followed']):
        raise a.c.ProbeFailure('property_hash_edge_unverified')
    from sample_readonly_lua_exports import make_decoder
    rva=0x4e78140;raw=s.read(image_base+rva,256)
    return {'status':'exact_key_hash_adapter_not_executed','rva':hex(rva),'bytes':256,'sha256':hashlib.sha256(raw).hexdigest(),'analysis':make_decoder()(raw,image_base+rva,image_base),'game_function_called':False}

def read_selected_property_buckets(s,schema,header,seed,image_base,image_size):
    """Only attr/combat hash buckets, <=8 nodes each; key equality CODE only."""
    sentinel=int.from_bytes(header[8:16],'little');nodes=int.from_bytes(header[24:32],'little')
    end=int.from_bytes(header[32:40],'little');mask=int.from_bytes(header[48:56],'little')
    if not 1<=mask<=4095 or mask&(mask+1) or end-nodes!=16*(mask+1):raise a.c.ProbeFailure('selected_property_bucket_layout')
    from sample_readonly_lua_exports import make_decoder
    dec=make_decoder();result=[];seen_callbacks=set()
    for name in ('attr','combat'):
        hash_value=a.c.lua.lua_hash(name,seed);bucket_addr=nodes+16*(hash_value&mask);bucket=s.read(bucket_addr,16)
        first=int.from_bytes(bucket[8:16],'little');last=int.from_bytes(bucket[:8],'little')
        row={'requested_key':name,'hash':hash_value,'records':[],'exact_key_verified':False}
        seen=set();node=first
        if node!=sentinel:
            for _ in range(8):
                if node in seen:raise a.c.ProbeFailure('selected_property_bucket_cycle')
                seen.add(node);raw=s.read(node,24);key=int.from_bytes(raw[16:24],'little')&~7
                keyhead=s.read(key,16);vtable=int.from_bytes(keyhead[:8],'little');actual_hash=int.from_bytes(keyhead[8:16],'little')
                record={'key_hash_matches':actual_hash==hash_value,'stored_key_hash':actual_hash}
                if not image_base<=vtable<=image_base+image_size-0x30:raise a.c.ProbeFailure('property_key_vtable_outside_image')
                target=int.from_bytes(s.read(vtable+0x28,8),'little')
                if not image_base<=target<=image_base+image_size-512:raise a.c.ProbeFailure('property_key_equality_outside_image')
                record['equality_rva']=hex(target-image_base)
                if target not in seen_callbacks:
                    seen_callbacks.add(target);code=s.read(target,512)
                    record['equality_code']={'rva':hex(target-image_base),'bytes':512,'sha256':hashlib.sha256(code).hexdigest(),'analysis':dec(code,target,image_base)}
                row['records'].append(record)
                if s.read(node,24)!=raw or s.read(key,16)!=keyhead:raise a.c.ProbeFailure('selected_property_key_changed')
                if node==last:break
                node=int.from_bytes(raw[8:16],'little')
            else:raise a.c.ProbeFailure('selected_property_bucket_bound')
        if s.read(bucket_addr,16)!=bucket:raise a.c.ProbeFailure('selected_property_bucket_changed')
        result.append(row)
    if s.read(schema,56)!=header:raise a.c.ProbeFailure('selected_property_schema_changed')
    return {'status':'two_named_bucket_metadata_only','records':result,'map_enumerated':False,
            'property_value_read':False,'game_function_called':False,'full_encounter_recording_ready':False}

def read_native_named_properties(s,override,schema,header,seed,image_base,image_size,keys):
    """Exact strings + bounded collision lookup, never a native getter call.

    A null uninitialized lazy property remains unavailable, never synthesized.
    """
    import struct
    if not isinstance(keys,tuple) or not 1<=len(keys)<=4 or not all(isinstance(k,str) and 0<len(k)<=32 for k in keys):
        raise a.c.ProbeFailure('native_named_property_key_bound')
    if hashlib.sha256(s.read(image_base+0x20b3300,512)).hexdigest()!='70307a48b4c9e7b88d6205f7fb97426e5d38f62187fa735938ea660def63f693':
        raise a.c.ProbeFailure('native_named_property_key_equality_changed')
    if hashlib.sha256(s.read(image_base+0x2ff2aa0,1024)).hexdigest()!='170b1082e41594244df59e1599b5768d3280947ba554f2f8dc83959067e0375c':
        raise a.c.ProbeFailure('native_named_property_value_reader_changed')
    table=s.read(image_base+0x2ff2cb0,24)
    targets=[int.from_bytes(table[i:i+4],'little') for i in range(0,24,4)]
    sentinel=int.from_bytes(header[8:16],'little');buckets=int.from_bytes(header[24:32],'little')
    end=int.from_bytes(header[32:40],'little');mask=int.from_bytes(header[48:56],'little')
    if not 1<=mask<=4095 or mask&(mask+1) or end-buckets!=16*(mask+1):raise a.c.ProbeFailure('native_named_property_hash_layout')
    data_ptr=s.read(override+0x18,8);data=int.from_bytes(data_ptr,'little');result=[];sampled_slots=[]
    for key in keys:
        hv=a.c.lua.lua_hash(key,seed);bucket_addr=buckets+16*(hv&mask);bucket=s.read(bucket_addr,16)
        last=int.from_bytes(bucket[:8],'little');node=int.from_bytes(bucket[8:16],'little');seen=set();row={'key':key,'status':'absent','exact_key_verified':False}
        if node!=sentinel:
            for _ in range(8):
                if node in seen:raise a.c.ProbeFailure('native_named_property_collision_cycle')
                seen.add(node);nb=s.read(node,32);kptr=int.from_bytes(nb[16:24],'little')&~7;kh=s.read(kptr,56)
                if int.from_bytes(kh[8:16],'little')==hv and kh[20]==1:
                    length=int.from_bytes(kh[40:48],'little');capacity=int.from_bytes(kh[48:56],'little')
                    if not length<=capacity<=4096:raise a.c.ProbeFailure('native_named_property_string_layout')
                    if length==len(key.encode('utf-8')):
                        text=s.read(int.from_bytes(kh[24:32],'little'),length) if capacity>=16 else kh[24:24+length]
                        if text==key.encode('utf-8'):
                            descriptor=int.from_bytes(nb[24:32],'little');dh=s.read(descriptor,8);idx=int.from_bytes(dh[:4],'little',signed=True)
                            if not 0<=idx<512:raise a.c.ProbeFailure('native_named_property_index_bound')
                            slot_address=data+16*idx;slot=s.read(slot_address,16);sampled_slots.append((slot_address,slot));kind=slot[8];handler=targets[kind] if kind<len(targets) else None
                            row.update(status='raw_native_value',exact_key_verified=True,index=idx,native_kind=kind,handler_rva=hex(handler) if handler is not None else None)
                            if handler==0x2ff2b41:row['raw_value']=int.from_bytes(slot[:8],'little',signed=True)
                            elif handler==0x2ff2b70:
                                value=struct.unpack('<d',slot[:8])[0]
                                if not __import__('math').isfinite(value):raise a.c.ProbeFailure('native_named_property_nonfinite')
                                row['raw_value']=value
                            elif handler==0x2ff2aff:row['raw_value']=bool(slot[0])
                            elif handler==0x2ff2ba0 and key=='boss_fight_id':
                                row.update(status='native_string_value',raw_value=read_bounded_native_string(s,int.from_bytes(slot[:8],'little')))
                            elif handler==0x2ff2bf0:
                                ptr=int.from_bytes(slot[:8],'little')
                                row['status']='gc_object_present' if ptr else 'lazy_gc_property_uninitialized_not_called'
                                if ptr:
                                    gh=s.read(ptr,32);row['gc_tag']=gh[8]
                                    if gh[8]==12:
                                        row['_scoped_gc_object']={'type':'unknown','tag':0x4c,'pointer':hex(ptr)}
                            else:row['status']='unsupported_native_type_no_interpretation'
                            if s.read(descriptor,8)!=dh or s.read(data+16*idx,16)!=slot:raise a.c.ProbeFailure('native_named_property_value_changed')
                            if s.read(node,32)!=nb or s.read(kptr,56)!=kh:raise a.c.ProbeFailure('native_named_property_key_changed')
                            break
                if s.read(node,32)!=nb:raise a.c.ProbeFailure('native_named_property_node_changed')
                if node==last:break
                node=int.from_bytes(nb[8:16],'little')
            else:raise a.c.ProbeFailure('native_named_property_collision_bound')
        if s.read(bucket_addr,16)!=bucket:raise a.c.ProbeFailure('native_named_property_bucket_changed')
        result.append(row)
    for slot_address,snapshot in sampled_slots:
        if s.read(slot_address,16)!=snapshot:raise a.c.ProbeFailure('native_named_property_group_changed')
    if s.read(schema,56)!=header or s.read(override+0x18,8)!=data_ptr:raise a.c.ProbeFailure('native_named_property_schema_changed')
    return result

def read_nested_native_properties(s,properties,seed,image_base,image_size):
    """Only exact salted attr.HP/HP_MAX/salt and combat fields, one NPC."""
    result=[]
    for parent,keys in (('attr',('HP','HP_MAX','salt')),('combat',('in_battle','boss_fight_id'))):
        record=next((v for v in properties if v['key']==parent),{})
        obj=record.get('_scoped_gc_object');row={'parent':parent,'status':'unavailable','values':[]}
        if obj is None:result.append(row);continue
        if record.get('exact_key_verified') is not True:raise a.c.ProbeFailure('nested_native_parent_key_unverified')
        addr=int(obj['pointer'],16);head=s.read(addr,64)
        if head[8]!=12 or head[24]!=0x4b or not 16<=int.from_bytes(head[48:56],'little')<=4096:
            raise a.c.ProbeFailure('nested_native_instance_layout')
        klass=int.from_bytes(head[16:24],'little');kb=s.read(klass,72)
        if kb[8]!=11 or kb[64]!=0x5a:raise a.c.ProbeFailure('nested_native_class_layout')
        name=w.scalar(s,a.c.lua.value(kb[24:40]));row['class_name']=name
        if (parent=='attr' and name!='NpcAttr') or (parent=='combat' and name!='NpcCombat'):
            raise a.c.ProbeFailure('nested_native_class_identity_changed')
        payload=s.read(addr+64,16)
        if payload[:2]!=s.read(image_base+0x58fcdfc,2):raise a.c.ProbeFailure('nested_native_map_type')
        native=int.from_bytes(payload[8:16],'little');sp=s.read(native+0x20,8);state=int.from_bytes(sp,'little')
        members=s.read(state+0x10,16);override=int.from_bytes(members[8:16],'little')
        if not override:row['status']='no_override';result.append(row);continue
        schema_bytes=s.read(override+0x10,8);schema=int.from_bytes(schema_bytes,'little')
        if not schema:row['status']='no_schema';result.append(row);continue
        h=s.read(schema,56)
        vals=read_native_named_properties(s,override,schema,h,seed,image_base,image_size,keys)
        for v in vals:
            v.pop('_scoped_gc_object',None)
            v['semantic_value_verified']=False
        row.update(status='salted_attributes_not_decoded' if parent=='attr' else 'raw_nested_native_values_not_encounter_verified',values=vals)
        if parent=='attr':
            row.update(attribute_value_decoded=False,hp_usable_for_recording=False,
                       reason='attr_get applies rm_salt(value,attr.salt); native slots are not plaintext HP')
        if s.read(addr,64)!=head or s.read(addr+64,16)!=payload or s.read(native+0x20,8)!=sp or s.read(state+0x10,16)!=members or s.read(override+0x10,8)!=schema_bytes:
            raise a.c.ProbeFailure('nested_native_path_changed')
        result.append(row)
    for v in properties:v.pop('_scoped_gc_object',None)
    return {'status':'one_npc_named_raw_values_only','records':result,
            'boss_identity_verified':False,'fight_link_verified':False,'full_encounter_recording_ready':False}


def read_bounded_native_string(s,address):
    """MSVC native string per pinned override getter; exact field only, max256 bytes."""
    raw=s.read(address,32);length=int.from_bytes(raw[16:24],'little');capacity=int.from_bytes(raw[24:32],'little')
    if not 0<=length<=256 or not length<=capacity<=4096:raise a.c.ProbeFailure('native_property_string_bound')
    if capacity<16:
        if length>15:raise a.c.ProbeFailure('native_property_string_inline_bound')
        text=raw[:length]
        if raw[length]!=0:raise a.c.ProbeFailure('native_property_string_terminator')
    else:
        pointer=int.from_bytes(raw[:8],'little');data=s.read(pointer,length+1)
        if data[-1]!=0:raise a.c.ProbeFailure('native_property_string_terminator')
        text=data[:-1]
        if s.read(pointer,length+1)!=data:raise a.c.ProbeFailure('native_property_string_changed')
    if s.read(address,32)!=raw:raise a.c.ProbeFailure('native_property_string_header_changed')
    return text.decode('utf-8','strict')
