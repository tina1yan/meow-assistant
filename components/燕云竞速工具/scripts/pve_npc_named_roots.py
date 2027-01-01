"""Bounded named NPC properties; never call getters or infer Boss identity.
Missing instance-own fields do not prove missing native properties.
"""
from pathlib import Path
import copy
import hashlib
import json
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_cache as w

EVIDENCE = (
    ('hexm__client__entities__local__common_members__attr_base.json',
     '133fb89819c250eeb3c0a6cb7a63fc02b7f79374b3c1257ab145d48da58b5d97'),
    ('hexm__client__entities__local__npc_members__imp_attr.json',
     '4e4609bd5b495377dec8589207d9fe04565f1e952279c567381a6b6b1ab3ba6e'),
    ('hexm__client__entities__local__npc_members__imp_combat.json',
     '9e1f362e4a34fb60ef7bd7a49177327fbeccffc83f912e7177bd1da3dc9751fc'),
)

def verify_evidence():
    folder = Path(__file__).resolve().parents[1] / 'logs_research/npc_settlement_chain_20261024'
    for name, expected in EVIDENCE:
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected:
            raise a.c.ProbeFailure('npc_named_root_evidence_changed', detail=name)

def readable(value):
    return value.get('type') == 'table' or value.get('tag') in (0x4a, 0x4b, 0x4c, 0x5a)

def read_npc_named_roots(s, npc, seed):
    """Exact saved names only, bounded depth; no server registry/heap lookup."""
    fields = {}
    def lookup(parent, parent_path, key):
        path = parent_path + '.' + key
        if not a.exists(parent):
            fields[path] = {'type': 'unavailable', 'reason': 'parent_not_observed'}
            return {'type': 'missing'}
        if not readable(parent):
            fields[path] = {'type': 'unavailable', 'reason': 'unsupported_parent_not_expanded',
                            'parent_type': parent.get('type'), 'parent_tag': parent.get('tag')}
            return {'type': 'missing'}
        value = a.optional(s, parent, key, seed)
        row = {'type': value.get('type'), 'tag': value.get('tag')}
        if value.get('type') in ('integer', 'number', 'boolean', 'string'):
            row['raw_value'] = w.scalar(s, value)
        if value.get('type') in ('missing', 'nil'):
            row['reason'] = 'own_field_not_observed_native_backing_not_excluded'
        fields[path] = row
        return value
    fs = lookup(npc, 'npc', 'fake_server')
    attr = lookup(fs, 'npc.fake_server', 'attr')
    hp = lookup(attr, 'npc.fake_server.attr', 'HP')
    prop = lookup(fs, 'npc.fake_server', 'local_prop')
    local_attr = lookup(prop, 'npc.fake_server.local_prop', 'attr')
    local_hp = lookup(local_attr, 'npc.fake_server.local_prop.attr', 'HP')
    dynamic = lookup(local_attr, 'npc.fake_server.local_prop.attr', 'dynamic_attr')
    combat = lookup(fs, 'npc.fake_server', 'combat')
    lookup(combat, 'npc.fake_server.combat', 'in_battle')
    lookup(combat, 'npc.fake_server.combat', 'boss_fight_id')
    return {'source': 'current_scene_unlocked_npc_named_fields',
            'fields': fields, 'runtime_schema_verified': False,
            'boss_identity_verified': False, 'fight_link_verified': False,
            'kill_signal_verified': False, 'full_encounter_recording_ready': False,
            'native_getter_executed': False,
            'note': 'Raw candidates only; missing own fields are not proof of absent native data.'}


PROPERTY_PROOFS = (
    ('readonly_custom_instance_get_20261024/probe_result.json',
     '2c1738c5f61556ee72b871b6a3297e6dc33551d01ab7b0a5c4634922a40c7b18',
     'custom_instance_get_context'),
    ('readonly_pve_property_dispatch_20261024/probe_result.json',
     '52d3f9165d6a37caf225f07cda1ae35ab496425666b0d28124fec1cc52ce4aab',
     'custom_index_slot_resolver'),
)
NAMED_DESCRIPTORS = ('fake_server', '_get_fake_server', 'get_server_entity',
                     'get_hp', 'get_max_hp', 'get_combat_data', 'prop_get', 'get_server_id')

def property_anchor_plan():
    import json
    root = Path(__file__).resolve().parents[1] / 'logs_research'
    result = []
    for relative, digest, label in PROPERTY_PROOFS:
        raw = (root / relative).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise a.c.ProbeFailure('npc_property_evidence_changed', detail=relative)
        report = json.loads(raw)['game_probe']
        if report.get('handle_closed') is not True:
            raise a.c.ProbeFailure('npc_property_evidence_handle')
        sample = next(row for row in report['samples'] if row['label'] == label)
        result.append({'label': label, 'rva': int(sample['rva'], 16),
                       'bytes': sample['bytes'], 'sha256': sample['sha256']})
    return result

def verify_property_live_anchors(s, image_base):
    result = []
    for row in property_anchor_plan():
        digest = hashlib.sha256(s.read(image_base + row['rva'], row['bytes'])).hexdigest()
        if digest != row['sha256']:
            raise a.c.ProbeFailure('npc_live_property_code_changed', detail=row['label'])
        result.append(dict(row, matches=True))
    return result

class _DescriptorProofReader(a.c.PveSession):
    """Record exact static metadata reads; all real reads keep source limits."""
    def __init__(self, source):
        self.source = source
        self.snapshots = {}
        self.snapshot_bytes = 0
    def read(self, address, size):
        raw = self.source.read(address, size)
        key = (address, size)
        previous = self.snapshots.get(key)
        if previous is not None and previous != raw:
            raise a.c.ProbeFailure('npc_descriptor_batch_metadata_changed')
        if previous is None:
            if len(self.snapshots) >= 2048 or self.snapshot_bytes + len(raw) > 256 * 1024:
                raise a.c.ProbeFailure('npc_descriptor_batch_proof_bound')
            self.snapshots[key] = raw
            self.snapshot_bytes += len(raw)
        return raw


class DescriptorBatch:
    """One discovery invocation only. Never reuse proof across polls/scenes.

    Per-instance IDs/class pointers are still read independently. Class lookup
    and exact body proofs are shared only for identical class/seed/specs, then
    EVERY byte used by those proofs is freshly checked before discovery returns.
    This is not a cache of arbitrary mutable game state.
    """
    def __init__(self, source):
        self.source = source
        self.reader = _DescriptorProofReader(source)
        self.chains = {}
        self.finished = False
        self.hits = 0
        self.instances = {}
    def chain(self, s, klass, seed, named_keys, runtime_route_specs):
        if s is not self.source or self.finished:
            raise a.c.ProbeFailure('npc_descriptor_batch_scope_changed')
        key = (klass, seed, named_keys, json.dumps(runtime_route_specs, sort_keys=True, allow_nan=False))
        if key not in self.chains:
            from pve_unlocked_candidates import MAX_NPCS
            if len(self.chains) >= MAX_NPCS:
                raise a.c.ProbeFailure('npc_descriptor_batch_class_bound')
            self.chains[key] = _read_class_chain(self.reader, klass, seed, named_keys, runtime_route_specs)
        else:
            self.hits += 1
        return copy.deepcopy(self.chains[key])
    def pin_instance(self, address, head):
        from pve_unlocked_candidates import MAX_NPCS
        if self.finished or (len(self.instances) >= MAX_NPCS and address not in self.instances):
            raise a.c.ProbeFailure('npc_descriptor_batch_instance_bound')
        self.instances[address] = head
    def finish(self):
        if self.finished:
            raise a.c.ProbeFailure('npc_descriptor_batch_already_closed')
        self.finished = True
        for (address, size), snapshot in self.reader.snapshots.items():
            if self.source.read(address, size) != snapshot:
                raise a.c.ProbeFailure('npc_descriptor_batch_metadata_changed')
        for address, head in self.instances.items():
            if self.source.read(address, len(head)) != head:
                raise a.c.ProbeFailure('npc_descriptor_batch_instance_changed')
        return {'status': 'exact_class_proof_bytes_revalidated',
                'distinct_class_proofs': len(self.chains), 'reused_class_proofs': self.hits,
                'guarded_instances': len(self.instances),
                'guard_reads': len(self.reader.snapshots), 'guard_bytes': self.reader.snapshot_bytes,
                'cross_session_cache': False, 'per_instance_identity_skipped': False}


def _read_class_chain(s, klass, seed, named_keys, runtime_route_specs):
    seen = set(); chain = []
    def describe(value):
        row = {'type': value.get('type'), 'tag': value.get('tag')}
        if value.get('type') in ('integer', 'number', 'boolean', 'string'):
            row['raw_value'] = w.scalar(s, value)
        return row
    for _ in range(12):
        if klass in seen:
            raise a.c.ProbeFailure('npc_descriptor_class_cycle')
        seen.add(klass)
        raw = s.read(klass, 160)
        if raw[8] != 11 or raw[64] != 0x5a:
            raise a.c.ProbeFailure('npc_descriptor_class_layout')
        name = w.scalar(s, a.c.lua.value(raw[24:40]))
        base = a.c.lua.value(raw[40:56])
        index = a.c.lua.value(raw[136:152])
        fields = {}
        for key in named_keys:
            value = s.map_lookup(int.from_bytes(raw[56:64], 'little'), key, seed)
            fields[key] = describe(value)
            if runtime_route_specs and name=='BaseNpc' and key in runtime_route_specs:
                from pve_npc_runtime_routes import read_exact_body
                fields[key]['verified_runtime_body']=read_exact_body(s,value,runtime_route_specs[key])
        chain.append({'class_name': name, 'index_slot': describe(index),
                      'named_class_fields': fields})
        if s.read(klass, 160) != raw:
            raise a.c.ProbeFailure('npc_descriptor_class_changed')
        if base.get('type') == 'nil':
            break
        if base.get('tag') != 0x4b:
            raise a.c.ProbeFailure('npc_descriptor_base_type')
        klass = int(base['pointer'], 16)
    else:
        raise a.c.ProbeFailure('npc_descriptor_class_bound')
    return chain


def read_npc_class_descriptors(s, npc, seed, *, runtime_route_specs=None, named_keys=NAMED_DESCRIPTORS, descriptor_batch=None):
    """Class own-map names + index slot only; no descriptor/getter evaluation."""
    if not isinstance(named_keys,tuple) or not 1<=len(named_keys)<=12 or not all(isinstance(k,str) and len(k)<64 for k in named_keys):
        raise a.c.ProbeFailure('npc_descriptor_key_bound')
    if npc.get('tag') != 0x4c:
        raise a.c.ProbeFailure('npc_descriptor_not_instance')
    address = int(npc['pointer'], 16)
    head = s.read(address, 32)
    if head[8] != 12 or head[24] != 0x4b:
        raise a.c.ProbeFailure('npc_descriptor_instance_layout')
    klass = int.from_bytes(head[16:24], 'little')
    if descriptor_batch is None:
        chain = _read_class_chain(s, klass, seed, named_keys, runtime_route_specs)
    else:
        descriptor_batch.pin_instance(address, head)
        chain = descriptor_batch.chain(s, klass, seed, named_keys, runtime_route_specs)
    if s.read(address, 32) != head:
        raise a.c.ProbeFailure('npc_descriptor_instance_changed')
    def describe(value):
        row = {'type': value.get('type'), 'tag': value.get('tag')}
        if value.get('type') in ('integer', 'number', 'boolean', 'string'):
            row['raw_value'] = w.scalar(s, value)
        return row
    identity_fields={}
    if runtime_route_specs:
        for key in ('server_entity_id','entity_id'):
            identity_fields[key]=describe(a.optional(s,npc,key,seed))
    return {'status': 'named_class_metadata_only', 'chain': chain, 'raw_server_identity_fields':identity_fields,
            'native_property_backing_verified': False, 'game_function_called': False,
            'boss_identity_verified': False, 'runtime_schema_verified': False}
