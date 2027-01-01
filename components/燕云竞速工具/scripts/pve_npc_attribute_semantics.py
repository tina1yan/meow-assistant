"""Bounded read-only attribute representation evidence. No native calls or decoding guesses."""
from pathlib import Path
import hashlib,json
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_cache as w
ROOT=Path(__file__).resolve().parents[1]
EVIDENCE=ROOT/'logs_research/pve_server_property_storage_0356083817_20261025/hp_semantics'
ATTR_STATIC=EVIDENCE/'server/hexm__client__entities__server__common_members__attr_base.json'
ATTR_SHA='1783a80282ac9b1730fd65a47225147f21fc0ec10868b78b1f3995e2cb597e1e'
SOURCE=EVIDENCE/'attr_get_hypothesis.lua'
SOURCE_SHA='dbd641b99ccf572fb21d56d0d8505de14442c280cf6a3cdaf59a980459f125c3'
BOSS_TAG=EVIDENCE/'boss_identity/hexm__common__tag.json'
BOSS_TAG_SHA='a3df16a8ba6ce041441daebd5a79c54403d1dee9beb6e3ceb342807a65f446b7'

def verify_static_salt_route():
    from verify_pve_space_data_chain import LuaRuntime,Reader,compare_words
    for path,digest in ((ATTR_STATIC,ATTR_SHA),(SOURCE,SOURCE_SHA)):
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise a.c.ProbeFailure('attribute_salt_static_evidence_changed')
    root=json.loads(ATTR_STATIC.read_text('utf-8'))['chunk']
    game=next(v for v in root['protos'] if v['path']=='main.4')
    lua=LuaRuntime(encoding=None,register_eval=False,register_builtins=False)
    stock=Reader(lua.eval(b'string.dump')(lua.execute(SOURCE.read_bytes()),False)).read()['chunk']
    mapping=json.loads((ROOT/'logs_research/npc_settlement_chain_20261024/chain_hypothesis_verification.json').read_text('utf-8'))['verified_local_opcode_map'].copy()
    # Both inferred opcodes are checked against every operand in the full function.
    for key,name in (('1','LOADI'),('75','EQI')):
        if key in mapping and mapping[key]!=name:raise a.c.ProbeFailure('attribute_salt_opcode_conflict')
        mapping[key]=name
    same=[(type(x).__name__,x) for x in stock['constants']]==[(type(x).__name__,x) for x in game['constants']]
    issues=compare_words(stock['code'],game['code'],mapping)
    bindings=[]
    for i,w in enumerate(root['code'][:-1]):
        n=root['code'][i+1]
        if mapping.get(str(w&127))=='CLOSURE' and w>>15==4 and mapping.get(str(n&127))=='SETFIELD' and (n>>24)&255==(w>>7)&255:
            bindings.append(root['constants'][(n>>16)&255])
    if not same or issues or bindings!=['attr_get']:raise a.c.ProbeFailure('attribute_salt_route_not_verified')
    return {'compiler_verified':True,'method_binding':bindings,'source':game['source'],
            'words':game['code'],'constants':game['constants'],'game_function_called':False,
            'plaintext_hp_verified':False,'finding':'normal attr_get returns rm_salt(v,self.attr.salt) for nonzero values'}


def verify_boss_tag_static():
    """Compiler proof for ECSTagComponent.is_boss; no game call or instance read."""
    from verify_pve_space_data_chain import LuaRuntime,Reader,compare_words
    raw=BOSS_TAG.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=BOSS_TAG_SHA:
        raise a.c.ProbeFailure('boss_tag_static_changed')
    root=json.loads(raw)['chunk'];game=root['protos'][118]
    lua=LuaRuntime(encoding=None,register_eval=False,register_builtins=False)
    source=b'local new_tag_consts=...;return function(self) return self:has_bit(new_tag_consts.TAG_BOSS_MONSTER) end'
    stock=Reader(lua.eval(b'string.dump')(lua.execute(source),False)).read()['chunk']
    mapping=json.loads((ROOT/'logs_research/npc_settlement_chain_20261024/chain_hypothesis_verification.json').read_text('utf-8'))['verified_local_opcode_map']
    binding=[]
    for i,word in enumerate(root['code'][:-1]):
        following=root['code'][i+1]
        if (mapping.get(str(word&127))=='CLOSURE' and word>>15==118
                and mapping.get(str(following&127))=='SETFIELD'):
            binding.append(root['constants'][(following>>16)&255])
    if stock['constants']!=game['constants'] or compare_words(stock['code'],game['code'],mapping) or binding!=['is_boss']:
        raise a.c.ProbeFailure('boss_tag_static_method_unverified')
    return {'compiler_verified':True,'method_binding':binding,'source':game['source'],
            'words':game['code'],'constants':game['constants'],'game_function_called':False}

def read_attribute_salt_binding(s,ctx,image_base,pe):
    """Only package.loaded.classext.formula_tree.rm_salt binding/code, never invoke it."""
    proof=verify_static_salt_route();seed=ctx['seed']
    package=s.lookup(ctx['globals'],'package',seed)
    loaded=a.optional(s,package,'loaded',seed)
    module=a.optional(s,loaded,'classext',seed)
    tree=a.optional(s,module,'formula_tree',seed)
    value=a.optional(s,tree,'rm_salt',seed)
    result={'status':'native_salt_binding_unavailable','static_proof':proof,'binding_type':value.get('type'),
            'binding_tag':value.get('tag'),'game_function_called':False,'attribute_value_decoded':False,
            'full_encounter_recording_ready':False}
    address=None;closure=None
    if value.get('tag')==0x16:address=int(value['pointer'],16)
    elif value.get('tag')==0x66:
        ptr=int(value['pointer'],16);closure=s.read(ptr,56)
        if closure[8]!=0x26 or not 0<=closure[16]<=8:raise a.c.ProbeFailure('attribute_salt_cclosure_layout')
        address=int.from_bytes(closure[32:40],'little')
        result['closure_upvalue_count']=closure[16]
    if address is None:return result
    rva=address-image_base;size=512
    if not any(v['rva']<=rva and rva+size<=v['rva']+v['virtual_size'] and v['flags']&0x20000000 for v in pe.sections):
        raise a.c.ProbeFailure('attribute_salt_binding_outside_executable_image')
    code=s.read(address,size)
    from sample_readonly_lua_exports import make_decoder
    result.update(status='exact_rm_salt_binding_code_not_executed',native_code={'rva':hex(rva),'bytes':size,
        'sha256':hashlib.sha256(code).hexdigest(),'analysis':make_decoder()(code,address,image_base)})
    if a.optional(s,tree,'rm_salt',seed)!=value:raise a.c.ProbeFailure('attribute_salt_binding_changed')
    if closure is not None:
        if hashlib.sha256(code).hexdigest()!='ddae50e40ed6d6aa87896d73deed158c66629ca4c0bf832d8f3e35890fbd4ed5' or rva!=0x216b470:
            raise a.c.ProbeFailure('attribute_salt_wrapper_changed')
        if closure[16]!=1:raise a.c.ProbeFailure('attribute_salt_upvalue_count_changed')
        up=a.c.lua.value(closure[40:56])
        result['upvalue_tag']=up.get('tag')
        if up.get('tag')!=2:raise a.c.ProbeFailure('attribute_salt_upvalue_not_lightuserdata')
        callback=int(up['pointer'],16);crva=callback-image_base
        if not any(v['rva']<=crva and crva+512<=v['rva']+v['virtual_size'] and v['flags']&0x20000000 for v in pe.sections):
            raise a.c.ProbeFailure('attribute_salt_callback_outside_image')
        raw=s.read(callback,512)
        result['callback_code']={'rva':hex(crva),'bytes':512,'sha256':hashlib.sha256(raw).hexdigest(),
                                 'analysis':make_decoder()(raw,callback,image_base)}
        if hashlib.sha256(raw).hexdigest()!='f9985e2dd6f959ace47a8367852b93594b28cce250cd3601916bfda042c57c4d' or crva!=0x216df20:
            raise a.c.ProbeFailure('attribute_salt_callback_changed')
        branches=result['callback_code']['analysis']['direct_branches_not_followed']
        leaves=[]
        for source,target,label in ((0x216dff4,0x4e77500,'salt_argument_value'),(0x216dfff,0x4e77870,'salt_integer_type_check'),(0x216e059,0x4e77b60,'salt_integer_extract')):
            if not any(int(v['from_rva'],16)==source and v['kind']=='call' and int(v['target_rva'],16)==target for v in branches):
                raise a.c.ProbeFailure('attribute_salt_leaf_edge_unverified')
            if not any(v['rva']<=target and target+256<=v['rva']+v['virtual_size'] and v['flags']&0x20000000 for v in pe.sections):
                raise a.c.ProbeFailure('attribute_salt_leaf_outside_image')
            leaf=s.read(image_base+target,256)
            leaves.append({'label':label,'rva':hex(target),'bytes':256,'sha256':hashlib.sha256(leaf).hexdigest(),
                           'analysis':make_decoder()(leaf,image_base+target,image_base)})
        result['leaf_code']=leaves
        if s.read(ptr,56)!=closure:raise a.c.ProbeFailure('attribute_salt_closure_changed')
    return result

CALLBACK_SHA='f9985e2dd6f959ace47a8367852b93594b28cce250cd3601916bfda042c57c4d'
LEAF_SHAS={'salt_argument_value':'8cee508a53f2f752c0b1ac4b1a0e86a313d249e93195fb88aa67381226bc6470',
            'salt_integer_type_check':'136549eedfa8b651766ab1e0547b38719185684a382e8ae0a6ef5cd70470cdab',
            'salt_integer_extract':'3f9ba253f996d634039a18d4a7006f201d0ba9ff778ec81a88b87ec8ef928355'}

def verify_runtime_attr_get(s,ctx,manager_metadata,image_base=None,pe=None):
    """Read exact 50-word inherited attr_get body on the ONE identity-matched server NPC."""
    import struct
    spec=verify_static_salt_route();seed=ctx['seed']
    rows=manager_metadata.get('matched_server_npc_roots',{}).get('records',[])
    if not rows or rows[0].get('identity_matches') is not True:raise a.c.ProbeFailure('salt_runtime_no_verified_npc')
    selected=rows[0]['server_id']
    package=s.lookup(ctx['globals'],'package',seed);loaded=a.optional(s,package,'loaded',seed)
    manager=a.optional(s,a.optional(s,loaded,'common.EntityManager',seed),'EntityManager',seed)
    registry=a.optional(s,manager,'_entities',seed);obj=a.optional(s,registry,selected,seed)
    if w.scalar(s,a.optional(s,obj,'id',seed))!=selected:raise a.c.ProbeFailure('salt_runtime_npc_identity_changed')
    descriptors=__import__('pve_npc_named_roots').read_npc_class_descriptors(s,obj,seed,named_keys=('tag',))
    tag_classes=[]
    for entry in descriptors['chain']:
        if entry['named_class_fields']['tag'].get('tag')==0x46:
            tag_classes.append(entry['class_name'])
    metadata_fields={}
    for key in ('npc_no','serial_id','tag'):
        v=a.optional(s,obj,key,seed);metadata_fields[key]={'type':v.get('type'),'tag':v.get('tag')}
        if v.get('type') in ('integer','number','string','boolean'):metadata_fields[key]['raw_value']=w.scalar(s,v)
        if key=='tag' and v.get('tag')==0x4c:
            metadata_fields[key]['class_metadata']=__import__('pve_npc_named_roots').read_npc_class_descriptors(s,v,seed,named_keys=('is_boss','has_bit','has_bit_ori'))
            if image_base is not None and pe is not None:
                metadata_fields[key]['native_tag_binding']=read_boss_tag_binding(s,v,ctx,image_base,pe)
        if key=='tag' and (v.get('tag') in (0x4c,0x4a) or v.get('type')=='table'):
            metadata_fields[key]['own_named_fields']={name:{'type':field.get('type'),'tag':field.get('tag')} for name in ('data','data0','_extra_bits') for field in [a.optional(s,v,name,seed)]}
    head=s.read(int(obj['pointer'],16),32)
    if obj.get('tag')!=0x4c or head[8]!=12 or head[24]!=0x4b:raise a.c.ProbeFailure('salt_runtime_npc_layout')
    klass=int.from_bytes(head[16:24],'little');seen=set();method=None;tag_source=None
    for _ in range(12):
        if klass in seen:raise a.c.ProbeFailure('salt_runtime_class_cycle')
        seen.add(klass);kb=s.read(klass,72)
        if kb[8]!=11 or kb[64]!=0x5a:raise a.c.ProbeFailure('salt_runtime_class_layout')
        if tag_source is None:
            tag_method=s.map_lookup(int.from_bytes(kb[56:64],'little'),'tag',seed)
            if tag_method.get('tag')==0x46:
                from pve_npc_runtime_routes import read_lua_source_only
                tag_source=read_lua_source_only(s,tag_method)
        candidate=s.map_lookup(int.from_bytes(kb[56:64],'little'),'attr_get',seed)
        if s.read(klass,72)!=kb:raise a.c.ProbeFailure('salt_runtime_class_changed')
        if candidate.get('tag')==0x46:method=candidate;break
        if candidate.get('type') not in ('nil','missing'):raise a.c.ProbeFailure('salt_runtime_getter_type')
        base=a.c.lua.value(kb[40:56])
        if base.get('tag')!=0x4b:raise a.c.ProbeFailure('salt_runtime_getter_absent')
        klass=int(base['pointer'],16)
    if method is None:raise a.c.ProbeFailure('salt_runtime_class_bound')
    address=int(method['pointer'],16);cb=s.read(address,40)
    if cb[8]!=6:raise a.c.ProbeFailure('salt_runtime_closure_layout')
    proto=int.from_bytes(cb[32:40],'little');pb=s.read(proto,72)
    if pb[8]!=14:raise a.c.ProbeFailure('salt_runtime_proto_layout')
    source=s.string(int.from_bytes(pb[64:72],'little'))
    if source!=spec['source']:raise a.c.ProbeFailure('salt_runtime_getter_source_changed')
    meta=int.from_bytes(pb[48:56],'little');mh=s.read(meta,32)
    codeptr=int.from_bytes(mh[24:32],'little');kptr=int.from_bytes(mh[16:24],'little')
    raw=s.read(codeptr,4*len(spec['words']))
    if list(struct.unpack('<'+'I'*len(spec['words']),raw))!=spec['words']:raise a.c.ProbeFailure('salt_runtime_getter_words_changed')
    for i,expected in enumerate(spec['constants']):
        value=w.scalar(s,a.c.lua.value(s.read(kptr+16*i,16)))
        if type(value)!=type(expected) or value!=expected:raise a.c.ProbeFailure('salt_runtime_getter_constant_changed')
    if s.read(address,40)!=cb or s.read(proto,72)!=pb or s.read(meta,32)!=mh or s.read(int(obj['pointer'],16),32)!=head:
        raise a.c.ProbeFailure('salt_runtime_method_changed')
    return {'status':'exact_attr_get_static_runtime_match_not_executed','server_id':selected,
            'source':source,'code_sha256':hashlib.sha256(raw).hexdigest(),'game_function_called':False,
            'tag_method_class_names':tag_classes,'tag_method_source_metadata':tag_source,'npc_identity_candidate_fields':metadata_fields}

def decode_salted_numeric(raw,salt):
    """Mirror proven native integer xor -> IEEE754 double; never execute native code."""
    import math,struct
    for value in (raw,salt):
        if type(value) is not int or not -(1<<63)<=value<(1<<63):
            raise a.c.ProbeFailure('salt_numeric_not_signed_int64')
    if raw==0:return 0.0  # Compiler-verified attr_get zero fast path.
    bits=(raw^salt)&((1<<64)-1)
    result=struct.unpack('<d',bits.to_bytes(8,'little'))[0]
    if not math.isfinite(result):raise a.c.ProbeFailure('salt_numeric_nonfinite')
    return result

def decode_current_npc_attributes(roots,binding,runtime):
    """Derived current sample only; no Boss promotion, trigger, kill or combat events."""
    if binding.get('static_proof',{}).get('compiler_verified') is not True or binding.get('callback_code',{}).get('sha256')!=CALLBACK_SHA:
        raise a.c.ProbeFailure('salt_decode_callback_not_verified')
    leaves=binding.get('leaf_code',[])
    if {x.get('label'):x.get('sha256') for x in leaves}!=LEAF_SHAS:raise a.c.ProbeFailure('salt_decode_integer_semantics_not_verified')
    if runtime.get('status')!='exact_attr_get_static_runtime_match_not_executed' or roots.get('server_id')!=runtime.get('server_id'):
        raise a.c.ProbeFailure('salt_decode_npc_method_not_verified')
    nested=roots.get('map_native_header',{}).get('nested_live_properties',{})
    attr=next((r for r in nested.get('records',[]) if r.get('parent')=='attr'),{})
    if attr.get('class_name')!='NpcAttr':raise a.c.ProbeFailure('salt_decode_attribute_class_changed')
    vals={v['key']:v for v in attr.get('values',[])}
    for key in ('HP','HP_MAX','salt'):
        v=vals.get(key,{})
        if v.get('exact_key_verified') is not True or v.get('handler_rva')!='0x2ff2b41' or type(v.get('raw_value')) is not int:
            raise a.c.ProbeFailure('salt_decode_field_unavailable')
    salt=vals['salt']['raw_value'];hp=decode_salted_numeric(vals['HP']['raw_value'],salt);maximum=decode_salted_numeric(vals['HP_MAX']['raw_value'],salt)
    if not 0<=hp<=maximum or maximum<=0:raise a.c.ProbeFailure('salt_decode_hp_range')
    boss=runtime.get('npc_identity_candidate_fields',{}).get('tag',{}).get('native_tag_binding',{}).get('boss_identity_verified') is True
    return {'status':'decoded_boss_attributes_not_encounter_verified' if boss else 'decoded_current_npc_attributes_not_boss_verified','server_id':runtime['server_id'],
            'hp':hp,'hp_max':maximum,'attribute_representation_verified':True,
            'source':'same_group_native_signed_int64_xor_salt_reinterpret_float64',
            'boss_identity_verified':boss,'fight_link_verified':False,'hp_usable_for_recording':False,
            'full_encounter_recording_ready':False,'game_function_called':False}


def read_boss_tag_binding(s,obj,ctx,image_base,pe):
    """Exact ECSTagComponent.is_boss and native has_bit binding only; no bit assumption."""
    from pve_npc_runtime_routes import read_exact_body
    from sample_readonly_lua_exports import make_decoder
    static=verify_boss_tag_static()
    head=s.read(int(obj['pointer'],16),64);klass=int.from_bytes(head[16:24],'little');kb=s.read(klass,72)
    if head[8]!=12 or kb[8]!=11 or kb[64]!=0x5a or w.scalar(s,a.c.lua.value(kb[24:40]))!='ECSTagComponent':
        raise a.c.ProbeFailure('boss_tag_class_changed')
    seed=ctx['seed'];cmap=int.from_bytes(kb[56:64],'little')
    method=s.map_lookup(cmap,'is_boss',seed);native=s.map_lookup(cmap,'has_bit',seed)
    result={'status':'tag_bit_binding_only_not_boss_verification','game_function_called':False,'boss_identity_verified':False,
            'is_boss_runtime':read_exact_body(s,method,{'source':static['source'],'words':static['words'],'constants':static['constants']}),
            'has_bit_tag':native.get('tag')}
    package=s.lookup(ctx['globals'],'package',seed);loaded=a.optional(s,package,'loaded',seed)
    tag_consts=a.optional(s,loaded,'hexm.common.consts.tag_consts',seed);new_tags=a.optional(s,tag_consts,'new_tags',seed)
    constant=a.optional(s,new_tags,'TAG_BOSS_MONSTER',seed)
    result['boss_bit_constant']={'type':constant.get('type'),'tag':constant.get('tag')}
    if constant.get('type') in ('integer','number'):result['boss_bit_constant']['raw_value']=w.scalar(s,constant)
    if native.get('tag')!=0x66:return result
    ptr=int(native['pointer'],16);closure=s.read(ptr,56)
    if closure[8]!=0x26 or closure[16]!=1:raise a.c.ProbeFailure('boss_tag_has_bit_closure_layout')
    dec=make_decoder()
    def code_at(target,label,size):
        rva=target-image_base
        if not any(v['rva']<=rva and rva+size<=v['rva']+v['virtual_size'] and v['flags']&0x20000000 for v in pe.sections):
            raise a.c.ProbeFailure('boss_tag_code_outside_image')
        raw=s.read(target,size)
        return {'label':label,'rva':hex(rva),'bytes':size,'sha256':hashlib.sha256(raw).hexdigest(),'analysis':dec(raw,target,image_base)}
    wrapper=int.from_bytes(closure[32:40],'little');result['has_bit_wrapper']=code_at(wrapper,'native_has_bit_wrapper',256)
    up=a.c.lua.value(closure[40:56]);result['upvalue_tag']=up.get('tag')
    if up.get('tag')==2:
        address=int(up['pointer'],16);rva=address-image_base
        section=next((v for v in pe.sections if v['rva']<=rva and rva+16<=v['rva']+v['virtual_size']),None)
        if section is None:
            result.update(status='unverified_has_bit_upvalue_not_followed',upvalue_in_selected_image=False)
            if result['has_bit_wrapper']['sha256']!='6b1fc55c3ecde1ab6db9b28413083cf19b68c923c63f8c7ab0e76b4e7e7527bc' or wrapper-image_base!=0x26eeda0:
                raise a.c.ProbeFailure('boss_tag_wrapper_changed')
            branches=result['has_bit_wrapper']['analysis']['direct_branches_not_followed']
            if not any(int(v['from_rva'],16)==0x26eede6 and v['kind']=='call' and int(v['target_rva'],16)==0x26dc8d0 for v in branches):
                raise a.c.ProbeFailure('boss_tag_payload_adapter_edge_unverified')
            result['has_bit_wrapper_full']=code_at(wrapper,'native_has_bit_wrapper_full',384)
            result['tag_payload_adapter']=code_at(image_base+0x26dc8d0,'native_tag_payload_adapter',512)
            if result['has_bit_wrapper_full']['sha256']!='f55c33ca8369dbabffbf47c3eb32f732e8996d132ee633b2bae0ee1f9b41b456' or result['tag_payload_adapter']['sha256']!='9ceb00e0a4b0161f2ef95253016217f6eb699bf28a9de2015c80078adbcd19ea':
                raise a.c.ProbeFailure('boss_tag_payload_code_changed')
            # Adapter calls 4e70160, whose instance branch returns instance+0x40.
            payload_code=s.read(image_base+0x4e70160,512)
            if hashlib.sha256(payload_code).hexdigest()!='45dc9ea6c58e7079ddcc83e85a6e186b5c5259c8ac59b89f9e46e9b3bdb13008':
                raise a.c.ProbeFailure('boss_tag_instance_adapter_changed')
            length=int.from_bytes(head[48:56],'little')
            if not 8<=length<=4096:raise a.c.ProbeFailure('boss_tag_native_payload_bound')
            if constant.get('type')!='integer' or w.scalar(s,constant)!=60:raise a.c.ProbeFailure('boss_tag_constant_unverified')
            payload=s.read(int(obj['pointer'],16)+64,8);bits_pointer=int.from_bytes(payload,'little')
            bit_bytes=s.read(bits_pointer,8);bit_word=int.from_bytes(bit_bytes,'little')
            result.update(status='native_boss_bit_read_not_encounter_verified',boss_bit_index=60,
                          native_boss_bit_set=bool(bit_word&(1<<60)),native_bit_representation_verified=True,
                          boss_identity_verified=bool(bit_word&(1<<60)))
            if s.read(bits_pointer,8)!=bit_bytes or s.read(int(obj['pointer'],16)+64,8)!=payload:
                raise a.c.ProbeFailure('boss_tag_bit_changed')
            if s.read(ptr,56)!=closure or s.read(int(obj['pointer'],16),64)!=head:raise a.c.ProbeFailure('boss_tag_closure_changed')
            return result
        if section['flags']&0x20000000:
            result['has_bit_callback']=code_at(address,'native_has_bit_callback',512)
        else:
            descriptor=s.read(address,16);callback=int.from_bytes(descriptor[8:16],'little')
            result['has_bit_callback']=code_at(callback,'native_has_bit_callback',512)
            if s.read(address,16)!=descriptor:raise a.c.ProbeFailure('boss_tag_descriptor_changed')
    if s.read(ptr,56)!=closure or s.read(int(obj['pointer'],16),64)!=head or s.read(klass,72)!=kb:
        raise a.c.ProbeFailure('boss_tag_metadata_changed')
    return result


def read_current_scene_boss_bits(s,ctx,candidates,runtime):
    """Check ALL bounded scene NPCs; no truncation, target lock or HP guess."""
    from pve_unlocked_candidates import MAX_NPCS
    gate=runtime.get('npc_identity_candidate_fields',{}).get('tag',{}).get('native_tag_binding',{})
    if gate.get('native_bit_representation_verified') is not True or gate.get('is_boss_runtime',{}).get('status')!='exact_static_body_matches_not_executed':
        raise a.c.ProbeFailure('scene_boss_bits_first_class_unverified')
    if not isinstance(candidates,list) or not 1<=len(candidates)<=MAX_NPCS:
        raise a.c.ProbeFailure('scene_boss_bits_candidate_bound')
    seed=ctx['seed'];package=s.lookup(ctx['globals'],'package',seed);loaded=a.optional(s,package,'loaded',seed)
    manager=a.optional(s,a.optional(s,loaded,'common.EntityManager',seed),'EntityManager',seed)
    registry=a.optional(s,manager,'_entities',seed)
    first=a.optional(s,registry,runtime['server_id'],seed);first_tag=a.optional(s,first,'tag',seed)
    fh=s.read(int(first_tag['pointer'],16),64);class_pointer=int.from_bytes(fh[16:24],'little')
    records=[];seen_local=set();seen_server=set();guards=[]
    for npc in candidates:
        identity=npc.get('class_descriptor_metadata',{}).get('raw_server_identity_fields',{})
        server_id=identity.get('server_entity_id',{});local_id=identity.get('entity_id',{})
        if server_id.get('type')=='string':selected=server_id.get('raw_value')
        elif server_id.get('type')=='nil' or (server_id.get('type')=='boolean' and server_id.get('raw_value') is False):
            selected=local_id.get('raw_value')
        else:raise a.c.ProbeFailure('scene_boss_bits_server_id_type')
        if local_id.get('raw_value')!=npc['entity_id'] or not isinstance(selected,str) or not selected or selected==ctx['entity_id']:
            raise a.c.ProbeFailure('scene_boss_bits_npc_identity')
        if npc['entity_id'] in seen_local or selected in seen_server:
            raise a.c.ProbeFailure('scene_boss_bits_duplicate_identity')
        seen_local.add(npc['entity_id']);seen_server.add(selected)
        obj=a.optional(s,registry,selected,seed)
        if w.scalar(s,a.optional(s,obj,'id',seed))!=selected:raise a.c.ProbeFailure('scene_boss_bits_server_identity_changed')
        tag=a.optional(s,obj,'tag',seed)
        if tag.get('tag')!=0x4c:raise a.c.ProbeFailure('scene_boss_bits_tag_type')
        addr=int(tag['pointer'],16);head=s.read(addr,64)
        if head[8]!=12 or head[24]!=0x4b or int.from_bytes(head[16:24],'little')!=class_pointer or not 8<=int.from_bytes(head[48:56],'little')<=4096:
            raise a.c.ProbeFailure('scene_boss_bits_class_changed')
        payload=s.read(addr+64,8);bits_pointer=int.from_bytes(payload,'little');word=s.read(bits_pointer,8)
        boss=bool(int.from_bytes(word,'little')&(1<<60))
        if s.read(bits_pointer,8)!=word or s.read(addr+64,8)!=payload or s.read(addr,64)!=head or a.optional(s,obj,'tag',seed)!=tag:
            raise a.c.ProbeFailure('scene_boss_bits_changed')
        guards.extend(((addr,head),(addr+64,payload),(bits_pointer,word)))
        records.append({'local_entity_id':npc['entity_id'],'server_id':selected,'boss_tag_set':boss,
                        'boss_identity_verified':boss,'fight_link_verified':False})
    for address,snapshot in guards:
        if s.read(address,len(snapshot))!=snapshot:raise a.c.ProbeFailure('scene_boss_bits_changed')
    if s.read(int(first_tag['pointer'],16),64)!=fh:raise a.c.ProbeFailure('scene_boss_bits_class_changed')
    if a.optional(s,manager,'_entities',seed)!=registry:raise a.c.ProbeFailure('scene_boss_bits_registry_changed')
    return {'status':'current_scene_bounded_exact_boss_tag_bits','candidate_limit':MAX_NPCS,
            'candidate_count':len(candidates),'all_candidates_checked':True,'records':records,
            'server_registry_enumerated':False,'game_function_called':False,'target_lock_required':False,
            'full_encounter_recording_ready':False}


def read_live_boss_sample(s,ctx,image_base,*,selected_id,expected_scene,expected_sid,inspect_death_contract=False,inspect_qi_candidates=False):
    """Fresh exact registry path each poll. Caller MUST verify code/static/runtime proof first."""
    import pve_npc_property_schema as schema
    if type(inspect_death_contract) is not bool:raise a.c.ProbeFailure('invalid_death_contract_flag')
    if type(inspect_qi_candidates) is not bool:raise a.c.ProbeFailure('invalid_qi_candidate_flag')
    qi_read_started=w.now() if inspect_qi_candidates else None
    death_contract=None
    if inspect_death_contract:
        from pve_npc_death_semantics import verify_runtime_death_contract
        death_contract=verify_runtime_death_contract(s,ctx,selected_id)
    seed=ctx['seed'];space=a.optional(s,ctx['game_globals'],'space',seed)
    if w.scalar(s,a.optional(s,space,'dungeon_sid',seed))!=expected_sid or w.scalar(s,a.optional(s,space,'_space_id',seed))!=expected_scene:
        raise a.c.ProbeFailure('live_boss_scene_changed')
    locals_=a.optional(s,space,'_entities',seed);local=a.optional(s,locals_,selected_id,seed)
    if w.scalar(s,a.optional(s,local,'id',seed))!=selected_id:raise a.c.ProbeFailure('live_boss_local_identity_missing')
    package=s.lookup(ctx['globals'],'package',seed);loaded=a.optional(s,package,'loaded',seed)
    manager=a.optional(s,a.optional(s,loaded,'common.EntityManager',seed),'EntityManager',seed)
    registry=a.optional(s,manager,'_entities',seed);obj=a.optional(s,registry,selected_id,seed)
    if w.scalar(s,a.optional(s,obj,'id',seed))!=selected_id:raise a.c.ProbeFailure('live_boss_server_identity_missing')
    tag=a.optional(s,obj,'tag',seed)
    if tag.get('tag')!=0x4c:raise a.c.ProbeFailure('live_boss_tag_type')
    tagaddr=int(tag['pointer'],16);th=s.read(tagaddr,64);tc=s.read(int.from_bytes(th[16:24],'little'),72)
    if th[8]!=12 or th[24]!=0x4b or tc[8]!=11 or tc[64]!=0x5a or w.scalar(s,a.c.lua.value(tc[24:40]))!='ECSTagComponent' or not 8<=int.from_bytes(th[48:56],'little')<=4096:
        raise a.c.ProbeFailure('live_boss_tag_layout')
    tp=s.read(tagaddr+64,8);bp=int.from_bytes(tp,'little');bits=s.read(bp,8)
    if not int.from_bytes(bits,'little')&(1<<60):raise a.c.ProbeFailure('live_boss_tag_not_set')
    area=a.optional(s,obj,'area',seed)
    if area.get('tag')!=0x4c:raise a.c.ProbeFailure('live_boss_area_type')
    aa=int(area['pointer'],16);ah=s.read(aa,64);payload=s.read(aa+64,16)
    if ah[8]!=12 or not 16<=int.from_bytes(ah[48:56],'little')<=4096 or payload[:2]!=s.read(image_base+0x58fd7b0,2):
        raise a.c.ProbeFailure('live_boss_area_layout')
    native=int.from_bytes(payload[8:16],'little');implbytes=s.read(native+16,8);impl=int.from_bytes(implbytes,'little')
    propbytes=s.read(impl+0x230,8);prop=int.from_bytes(propbytes,'little');ph=s.read(prop,64)
    if ph[8]!=12 or not 16<=int.from_bytes(ph[48:56],'little')<=4096:raise a.c.ProbeFailure('live_boss_property_layout')
    def native_map(addr,expected_class=None):
        head=s.read(addr,64);payload=s.read(addr+64,16)
        if head[8]!=12 or head[24]!=0x4b or not 16<=int.from_bytes(head[48:56],'little')<=4096 or payload[:2]!=s.read(image_base+0x58fcdfc,2):
            raise a.c.ProbeFailure('live_boss_map_layout')
        kb=s.read(int.from_bytes(head[16:24],'little'),72)
        if kb[8]!=11 or kb[64]!=0x5a:raise a.c.ProbeFailure('live_boss_map_class')
        if expected_class is not None and w.scalar(s,a.c.lua.value(kb[24:40]))!=expected_class:raise a.c.ProbeFailure('live_boss_property_class')
        ptr=int.from_bytes(payload[8:16],'little');sp=s.read(ptr+0x20,8);state=int.from_bytes(sp,'little');members=s.read(state+0x10,16)
        override=int.from_bytes(members[8:16],'little')
        if expected_class=='DynamicAttr' and not override:
            fallback=int.from_bytes(members[:8],'little')
            header=s.read(fallback+16,56) if fallback else None
            return None,fallback,header,[(addr,head),(addr+64,payload),(ptr+0x20,sp),(state+0x10,members),(int.from_bytes(head[16:24],'little'),kb)]
        scbytes=s.read(override+0x10,8);sc=int.from_bytes(scbytes,'little');header=s.read(sc,56)
        return override,sc,header,[(addr,head),(addr+64,payload),(ptr+0x20,sp),(state+0x10,members),(override+0x10,scbytes)]
    override,sc,h,guards=native_map(prop)
    parents=schema.read_native_named_properties(s,override,sc,h,seed,image_base,0,('attr','combat','dead_info'))
    values={}
    attr_fields=('HP','HP_MAX','salt','dynamic_attr') if inspect_qi_candidates else ('HP','HP_MAX','salt')
    for key,klass,fields in (('attr','NpcAttr',attr_fields),('combat','NpcCombat',('in_battle','boss_fight_id')),('dead_info','DeadInfo',('dead_state','dead_timestamp'))):
        parent=next((x for x in parents if x['key']==key),{});child=parent.get('_scoped_gc_object')
        if child is None:
            if key=='dead_info':values[key]=[];continue
            raise a.c.ProbeFailure('live_boss_required_property_unavailable')
        if parent.get('exact_key_verified') is not True:raise a.c.ProbeFailure('live_boss_parent_key_unverified')
        ov,ss,hh,gg=native_map(int(child['pointer'],16),klass);guards+=gg
        values[key]=schema.read_native_named_properties(s,ov,ss,hh,seed,image_base,0,fields)
    attrs={x['key']:x for x in values['attr']}
    for key in ('HP','HP_MAX','salt'):
        if attrs[key].get('handler_rva')!='0x2ff2b41' or attrs[key].get('exact_key_verified') is not True:
            raise a.c.ProbeFailure('live_boss_attr_not_signed_int64')
    hp=decode_salted_numeric(attrs['HP']['raw_value'],attrs['salt']['raw_value']);maximum=decode_salted_numeric(attrs['HP_MAX']['raw_value'],attrs['salt']['raw_value'])
    if not 0<=hp<=maximum or maximum<=0:raise a.c.ProbeFailure('live_boss_hp_range')
    qi_candidate=None
    if inspect_qi_candidates:
        dynamic=attrs.get('dynamic_attr',{})
        qi_candidate={'status':'dynamic_resource_unavailable','resource_id_candidate':2,
                      'current_key':'2','maximum_key_candidate':'2_MAX',
                      'current':None,'maximum':None,'fields':[],
                      'semantics_verified':False,'live_validated':False,
                      'recovery_interpolation_applied':False}
        child=dynamic.get('_scoped_gc_object')
        if child is not None:
            if dynamic.get('exact_key_verified') is not True:
                raise a.c.ProbeFailure('live_boss_qi_parent_key_unverified')
            ov,ss,hh,gg=native_map(int(child['pointer'],16),'DynamicAttr');guards+=gg
            if ov is None:
                if ss:
                    from boss_qi_native_fallback import read_fields
                    qi_candidate=normalize_qi_candidate_fields(read_fields(s,ss,hh,seed,image_base))
                else:
                    qi_candidate['status']='dynamic_resource_backing_unavailable'
            else:
                fields=schema.read_native_named_properties(s,ov,ss,hh,seed,image_base,0,('2','2_MAX'))
                qi_candidate=normalize_qi_candidate_fields(fields)
    combat={x['key']:x for x in values['combat']};battle=combat.get('in_battle',{}).get('raw_value');fight=combat.get('boss_fight_id',{}).get('raw_value')
    if type(battle) is not int or battle not in (0,1) or not isinstance(fight,str):raise a.c.ProbeFailure('live_boss_combat_shape')
    guards+=[(tagaddr,th),(tagaddr+64,tp),(bp,bits),(aa,ah),(aa+64,payload),(native+16,implbytes),(impl+0x230,propbytes)]
    for address,snapshot in guards:
        if s.read(address,len(snapshot))!=snapshot:raise a.c.ProbeFailure('live_boss_path_changed')
    if w.scalar(s,a.optional(s,space,'_space_id',seed))!=expected_scene or a.optional(s,obj,'area',seed)!=area or a.optional(s,obj,'tag',seed)!=tag:
        raise a.c.ProbeFailure('live_boss_end_identity_changed')
    death_properties=None
    if inspect_death_contract:
        from pve_npc_death_semantics import normalize_dead_info,bind_death_property_schema
        # DeadInfo's exact native class was checked by native_map before reading
        # these grouped slots; unavailable lazy properties remain absent.
        death_contract=bind_death_property_schema(values['dead_info'],death_contract,class_name='DeadInfo' if values['dead_info'] else None,target_id=selected_id)
        death_properties=normalize_dead_info(values['dead_info'],death_contract,target_id=selected_id,space_id=expected_scene,dungeon_sid=expected_sid)
    result={'timestamp':w.now(),'target_id':selected_id,'space_id':expected_scene,'dungeon_sid':expected_sid,
            'hp':hp,'hp_max':maximum,'boss_identity_verified':True,'attribute_representation_verified':True,
            'in_battle_candidate':battle,'boss_fight_id':fight,'dead_info_candidate':values['dead_info'],
            'death_contract_observation':death_contract,'death_properties':death_properties,
            'game_function_called':False,'target_lock_required':False}
    if inspect_qi_candidates:
        result['qi_read_started_at']=qi_read_started
        result['qi_resource_candidate']=qi_candidate
    return result


def normalize_qi_candidate_fields(fields):
    """Preserve exact dynamic slots without promoting an unverified resource."""
    import math
    result={'status':'raw_dynamic_resource_candidate_not_live_validated',
            'resource_id_candidate':2,'current_key':'2','maximum_key_candidate':'2_MAX',
            'current':None,'maximum':None,'fields':fields,
            'semantics_verified':False,'live_validated':False,
            'recovery_interpolation_applied':False}
    for key,name in (('2','current'),('2_MAX','maximum')):
        row=next((v for v in fields if v.get('key')==key),{})
        value=row.get('raw_value')
        numeric_handler=(row.get('handler_rva') in ('0x2ff2b41','0x2ff2b70') or
                         (row.get('storage')=='native_fallback_inline' and row.get('handler_rva') in ('0x2feb620','0x2feb64d')))
        if (row.get('exact_key_verified') is True and numeric_handler
                and type(value) in (int,float) and math.isfinite(value)):
            result[name]=value
    current,maximum=result['current'],result['maximum']
    result['numeric_range_consistent']=(current is not None and maximum is not None
                                       and maximum>0 and 0<=current<=maximum)
    if current is None or maximum is None:result['status']='dynamic_resource_fields_unavailable'
    elif not result['numeric_range_consistent']:result['status']='dynamic_resource_candidate_range_invalid'
    return result
