"""Bounded enumeration of ONE current PVE entity registry, not a heap scan.
NPC class is not Boss proof. No automatic target promotion, getter or game call.
"""
from yylogs.runtime_scope import is_supported_pve_sid
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_target_buffs as buffs
import watch_readonly_pve_cache as w
c=a.c
MAX_NODES=512
MAX_ENTITIES=128
MAX_NPCS=32

def registry_entries(s,bag):
    if not a.exists(bag):return []
    address=int(bag['pointer'],16)
    if bag['type']=='table':
        header=s.read(address,64);layout=s.table(address)
        if layout['alimit'] or not 0<=layout['lognodes']<=9:raise c.ProbeFailure('pve_entity_registry_bound')
        count=1<<layout['lognodes'];nodes=layout['nodes'];size=64
    elif bag.get('tag')==0x4a:
        header=s.read(address,40)
        if header[8]!=10 or header[20]>9:raise c.ProbeFailure('pve_entity_registry_bound')
        count=1<<header[20];nodes=int.from_bytes(header[24:32],'little');size=40
    else:raise c.ProbeFailure('unsupported_pve_entity_registry')
    if count>MAX_NODES:raise c.ProbeFailure('pve_entity_registry_bound')
    raw=s.read(nodes,count*24);out=[];seen=set()
    for index in range(count):
        node=raw[index*24:(index+1)*24];obj=c.lua.value(node)
        if obj['type']=='nil':continue
        if len(out)>=MAX_ENTITIES:raise c.ProbeFailure('pve_entity_count_bound')
        if node[9] not in (0x44,0x54):raise c.ProbeFailure('pve_entity_key_not_string')
        entity=s.string(int.from_bytes(node[16:24],'little'))
        if not entity or entity in seen:raise c.ProbeFailure('pve_entity_duplicate_or_empty_id')
        seen.add(entity)
        if obj.get('tag')!=0x4c:raise c.ProbeFailure('pve_entity_not_instance')
        out.append((entity,obj))
    if s.read(address,size)!=header or s.read(nodes,count*24)!=raw:raise c.ProbeFailure('pve_entity_registry_changed')
    return out

def discover_npc_candidates(s,space,seed,*,expected_sid=25,inspect_named_roots=False,inspect_property_metadata=False,runtime_route_specs=None):
    """IDs/classes/raw named HP only; no player payload or lock-field access."""
    if type(expected_sid) is not int or not is_supported_pve_sid(expected_sid):raise c.ProbeFailure('unapproved_candidate_preflight_sid')
    if type(inspect_named_roots) is not bool:raise c.ProbeFailure('invalid_named_root_probe_flag')
    if type(inspect_property_metadata) is not bool:raise c.ProbeFailure('invalid_property_metadata_flag')
    if inspect_property_metadata:
        from pve_npc_named_roots import read_npc_class_descriptors, DescriptorBatch
        descriptor_batch = DescriptorBatch(s)
    if inspect_named_roots:
        from pve_npc_named_roots import read_npc_named_roots,verify_evidence
        verify_evidence()
    def scalar(obj,key):return w.scalar(s,a.optional(s,obj,key,seed))
    if scalar(space,'dungeon_sid')!=expected_sid:return {'status':'outside_allowlisted_pve','candidates':[],'target_lock_required':False}
    scene=scalar(space,'_space_id');bag=a.optional(s,space,'_entities',seed)
    candidates=[]
    for entity,obj in registry_entries(s,bag):
        names=buffs.class_names(s,obj)
        if 'Npc' not in names:continue
        if len(candidates)>=MAX_NPCS:raise c.ProbeFailure('pve_npc_candidate_bound')
        if scalar(obj,'id')!=entity:raise c.ProbeFailure('pve_npc_registry_identity_mismatch')
        combat=a.optional(s,obj,'combat',seed);prop=a.optional(s,obj,'local_prop',seed)
        attr=a.optional(s,prop,'attr',seed) if a.exists(prop) else {'type':'missing'}
        candidates.append({'entity_id':entity,'class_names':names,'candidate_in_battle':scalar(combat,'in_battle') if a.exists(combat) else None,
                           'candidate_hp':scalar(attr,'HP') if a.exists(attr) else None,'boss_identity_verified':False,'runtime_schema_verified':False,'fight_link_verified':False})
        if inspect_named_roots:candidates[-1]['named_root_candidates']=read_npc_named_roots(s,obj,seed)
        if inspect_property_metadata:
            options={'runtime_route_specs':runtime_route_specs} if runtime_route_specs else {}
            candidates[-1]['class_descriptor_metadata']=read_npc_class_descriptors(s,obj,seed,descriptor_batch=descriptor_batch,**options)
    class_proof = descriptor_batch.finish() if inspect_property_metadata else None
    if scalar(space,'dungeon_sid')!=expected_sid or scalar(space,'_space_id')!=scene or a.optional(s,space,'_entities',seed)!=bag:raise c.ProbeFailure('pve_candidate_scope_changed')
    return {'status':'npc_candidates_only_not_boss_identity','source':'G.space._entities','class_proof_batch':class_proof,'space_id':scene,'target_lock_required':False,'candidates':candidates,'selected_target':None,
            'reason':'NPC class/HP is not Boss proof; missing HP is unknown, not zero. No target promotion or live trigger.'}
