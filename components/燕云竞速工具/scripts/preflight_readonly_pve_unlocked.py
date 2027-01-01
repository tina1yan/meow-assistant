"""One bounded unlocked-scene preflight; no combat cache or target calls.
User authorizes the UAC launcher separately. Never retry failed game access.
"""
from pathlib import Path
import sys, argparse, json, hashlib, time
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from yylogs.runtime_scope import is_supported_pve_sid
import verify_postpatch_pve_identity as identity
import pve_unlocked_candidates as candidates
from probe_readonly_without_debug import execute_once
c, a, w = identity.c, identity.a, identity.w
MAX_BYTES = 512 * 1024
MAX_CALLS = 8000
SECONDS = 6
SUCCESS = 'unlocked_scene_candidates_checked_not_boss_verified'

class Session(c.PveSession):
    def __init__(self, *args, **kwargs):
        # The inherited named-lookup reader must enforce this preflight's
        # declared limits, not its unrelated 4096-call default. Other readers
        # (including HP polls) retain their own budgets.
        kwargs.setdefault("max_calls", MAX_CALLS)
        kwargs.setdefault("max_bytes", MAX_BYTES)
        super().__init__(*args, **kwargs)
        self.deadline = time.monotonic() + SECONDS
    def read(self, address, size):
        if time.monotonic() >= self.deadline:
            raise c.ProbeFailure('unlocked_preflight_deadline')
        if self.report['read_calls_attempted'] >= MAX_CALLS or self.report['requested_bytes'] + size > MAX_BYTES:
            raise c.ProbeFailure('unlocked_preflight_read_budget')
        return super().read(address, size)

def inspect_scene(s, ctx, diagnostics=None, *, expected_sid=25, inspect_named_roots=False, inspect_property_metadata=False, runtime_route_specs=None):
    if type(expected_sid) is not int or not is_supported_pve_sid(expected_sid):
        raise c.ProbeFailure('unapproved_preflight_sid')
    if not isinstance(ctx.get('entity_id'),str) or not ctx['entity_id'].strip():
        raise c.ProbeFailure('unlocked_preflight_own_entity_changed')
    seed, G = ctx['seed'], ctx['game_globals']
    space = a.optional(s, G, 'space', seed)
    sid_field = a.optional(s, space, 'dungeon_sid', seed)
    sid = w.scalar(s, sid_field)
    evidence = {'account': None, 'numeric_account_id_verified': False,
                'own_entity_id': ctx['entity_id'], 'expected_entity_matches': True, 'identity_mode': 'current_session_local_server_agreement',
                'observed_sid': sid, 'sid_field_type': sid_field.get('type'),
                'expected_sid': expected_sid, 'in_allowlisted_pve': sid == expected_sid, 'candidate_registry_read': False}
    if diagnostics is not None:
        diagnostics.update(evidence)
    if sid != expected_sid:
        raise c.ProbeFailure('unlocked_preflight_outside_selected_sid',
                             detail=json.dumps(evidence, ensure_ascii=False, allow_nan=False))
    scene_id = w.scalar(s, a.optional(s, space, '_space_id', seed))
    if not isinstance(scene_id, str) or not scene_id:
        raise c.ProbeFailure('unlocked_preflight_no_scene_id')
    if diagnostics is not None:
        diagnostics['candidate_registry_read'] = True
    options = {'expected_sid': expected_sid}
    if inspect_named_roots:
        options['inspect_named_roots'] = True
    if inspect_property_metadata:
        options['inspect_property_metadata'] = True
    if runtime_route_specs:
        options['runtime_route_specs'] = runtime_route_specs
    discovered = candidates.discover_npc_candidates(s, space, seed, **options)
    if a.optional(s, G, 'space', seed) != space or w.scalar(s, a.optional(s, space, 'dungeon_sid', seed)) != expected_sid or w.scalar(s, a.optional(s, space, '_space_id', seed)) != scene_id:
        raise c.ProbeFailure('unlocked_preflight_scene_changed')
    return {'account': None, 'numeric_account_id_verified': False,
            'own_entity_id': ctx['entity_id'], 'expected_entity_matches': True, 'identity_mode': 'current_session_local_server_agreement',
            'dungeon_sid': sid, 'space_id': scene_id, 'npc_discovery': discovered,
            'target_lock_required': False, 'combat_payload_read': False,
            'boss_identity_verified': False, 'fight_link_verified': False,
            'full_encounter_recording_ready': False}

def select_verified_live_boss(report, *, decode_attribute_values, inspect_scene_boss_bits, require_unique=False):
    """Selection is by validated current-scene tag, not target lock/NPC order."""
    if require_unique:
        if not decode_attribute_values or not inspect_scene_boss_bits:raise c.ProbeFailure('unique_boss_requires_verified_scene_bits')
        bosses=[row for row in report.get('scene_boss_bits',{}).get('records',[]) if row.get('boss_identity_verified') is True and row.get('boss_tag_set') is True]
        if len(bosses)!=1:raise c.ProbeFailure('scene_boss_not_unique_no_target_guess')
        return bosses[0]['server_id']
    if not decode_attribute_values or report.get('decoded_npc_attributes',{}).get('boss_identity_verified') is not True:
        raise c.ProbeFailure('live_boss_sample_not_verified')
    return report['decoded_npc_attributes']['server_id']

def collect(pid, root, pe, config, plan, api=None, on_verified=None):
    r = dict(timestamp=w.now(), pid=pid, status='preflight', read_calls_attempted=0,
             requested_bytes=0, bytes_transferred=0, handle_closed=None,
             target_writes=False, injection_or_hook=False, game_function_calls=False,
             heap_scan=False, automatic_retry=False, combat_payload_read=False,
             target_lock_required=False, maximum_read_bytes=MAX_BYTES,
             maximum_read_calls=MAX_CALLS, maximum_seconds=SECONDS,
             old_heap_pointers_reused=False, full_encounter_recording_ready=False)
    handle = None
    try:
        inspect_boss_death_contract = config.get('inspect_boss_death_contract', False)
        if type(inspect_boss_death_contract) is not bool or (inspect_boss_death_contract and config.get('inspect_live_boss_sample') is not True):
            raise c.ProbeFailure('invalid_death_contract_flag')
        if inspect_boss_death_contract:
            from pve_npc_death_semantics import verify_static_death_contract
            r['death_static_contract']=verify_static_death_contract()
        r['inspect_boss_death_contract']=inspect_boss_death_contract
        expected_sid = config.get('pve_sid', 25)
        if type(expected_sid) is not int or not is_supported_pve_sid(expected_sid):
            raise c.ProbeFailure('unapproved_preflight_sid')
        inspect_named_roots = config.get('inspect_named_roots', False)
        if type(inspect_named_roots) is not bool:
            raise c.ProbeFailure('invalid_named_root_probe_flag')
        if inspect_named_roots:
            from pve_npc_named_roots import verify_evidence
            verify_evidence()
        inspect_property_metadata = config.get('inspect_property_metadata', False)
        if type(inspect_property_metadata) is not bool:
            raise c.ProbeFailure('invalid_property_metadata_flag')
        if inspect_property_metadata:
            from pve_npc_named_roots import property_anchor_plan
            property_anchor_plan()
        inspect_runtime_routes = config.get('inspect_runtime_routes', False)
        if type(inspect_runtime_routes) is not bool or (inspect_runtime_routes and not inspect_property_metadata):
            raise c.ProbeFailure('invalid_runtime_route_flag')
        runtime_route_specs = None
        if inspect_runtime_routes:
            from pve_npc_runtime_routes import verify_static_routes, verify_manager_static
            from inspect_readonly_pve_method_body import verify_evidence
            verify_evidence()
            runtime_route_specs = verify_static_routes()
            verify_manager_static()
        inspect_server_property_schema = config.get('inspect_server_property_schema', False)
        if type(inspect_server_property_schema) is not bool or (inspect_server_property_schema and not inspect_runtime_routes):
            raise c.ProbeFailure('invalid_server_property_schema_flag')
        if inspect_server_property_schema:
            from pve_npc_property_schema import verify_static_evidence
            verify_static_evidence()
        inspect_server_property_dispatch = config.get('inspect_server_property_dispatch', False)
        if type(inspect_server_property_dispatch) is not bool or (inspect_server_property_dispatch and not inspect_server_property_schema):
            raise c.ProbeFailure('invalid_server_property_dispatch_flag')
        if inspect_server_property_dispatch:
            from pve_npc_property_schema import verify_entity_property_route
            r['entity_property_route_static_proof'] = verify_entity_property_route()
        inspect_server_area_metadata = config.get('inspect_server_area_metadata', False)
        if type(inspect_server_area_metadata) is not bool or (inspect_server_area_metadata and not inspect_server_property_dispatch):
            raise c.ProbeFailure('invalid_server_area_metadata_flag')
        inspect_area_prop_code = config.get('inspect_area_prop_code', False)
        if type(inspect_area_prop_code) is not bool or (inspect_area_prop_code and not inspect_server_area_metadata):
            raise c.ProbeFailure('invalid_area_prop_code_flag')
        inspect_area_prop_followup = config.get('inspect_area_prop_followup', False)
        if type(inspect_area_prop_followup) is not bool or (inspect_area_prop_followup and not inspect_area_prop_code):
            raise c.ProbeFailure('invalid_area_prop_followup_flag')
        inspect_area_adapter_leaves = config.get('inspect_area_adapter_leaves', False)
        if type(inspect_area_adapter_leaves) is not bool or (inspect_area_adapter_leaves and not inspect_area_prop_followup):
            raise c.ProbeFailure('invalid_area_adapter_leaves_flag')
        inspect_area_native_binding = config.get('inspect_area_native_binding', False)
        if type(inspect_area_native_binding) is not bool or (inspect_area_native_binding and not inspect_area_adapter_leaves):
            raise c.ProbeFailure('invalid_area_native_binding_flag')
        inspect_area_prop_upvalue_type = config.get('inspect_area_prop_upvalue_type', False)
        if type(inspect_area_prop_upvalue_type) is not bool or (inspect_area_prop_upvalue_type and (not inspect_server_area_metadata or inspect_area_native_binding)):
            raise c.ProbeFailure('invalid_area_prop_upvalue_type_flag')
        r['inspect_area_prop_upvalue_type'] = inspect_area_prop_upvalue_type
        inspect_area_property_roots = config.get('inspect_area_property_roots', False)
        if type(inspect_area_property_roots) is not bool or (inspect_area_property_roots and not inspect_area_native_binding):
            raise c.ProbeFailure('invalid_area_property_roots_flag')
        inspect_area_property_gc_object = config.get('inspect_area_property_gc_object', False)
        if type(inspect_area_property_gc_object) is not bool or (inspect_area_property_gc_object and not inspect_area_property_roots):
            raise c.ProbeFailure('invalid_area_property_gc_object_flag')
        inspect_area_map_native = config.get('inspect_area_map_native', False)
        if type(inspect_area_map_native) is not bool or (inspect_area_map_native and not inspect_area_property_gc_object):
            raise c.ProbeFailure('invalid_area_map_native_flag')
        inspect_area_map_lookup = config.get('inspect_area_map_lookup', False)
        if type(inspect_area_map_lookup) is not bool or (inspect_area_map_lookup and not inspect_area_map_native):
            raise c.ProbeFailure('invalid_area_map_lookup_flag')
        inspect_area_map_backing = config.get('inspect_area_map_backing', False)
        if type(inspect_area_map_backing) is not bool or (inspect_area_map_backing and not inspect_area_map_lookup):
            raise c.ProbeFailure('invalid_area_map_backing_flag')
        inspect_map_index_code = config.get('inspect_map_index_code', False)
        if type(inspect_map_index_code) is not bool or (inspect_map_index_code and not inspect_area_map_backing):
            raise c.ProbeFailure('invalid_map_index_code_flag')
        inspect_property_hash = config.get('inspect_property_hash', False)
        if type(inspect_property_hash) is not bool or (inspect_property_hash and not inspect_map_index_code):
            raise c.ProbeFailure('invalid_property_hash_flag')
        inspect_property_key_buckets = config.get('inspect_property_key_buckets', False)
        if type(inspect_property_key_buckets) is not bool or (inspect_property_key_buckets and not inspect_property_hash):
            raise c.ProbeFailure('invalid_property_key_buckets_flag')
        inspect_verified_native_values = config.get('inspect_verified_native_values', False)
        if type(inspect_verified_native_values) is not bool or (inspect_verified_native_values and not inspect_property_key_buckets):
            raise c.ProbeFailure('invalid_verified_native_values_flag')
        inspect_nested_native_values = config.get('inspect_nested_native_values', False)
        if type(inspect_nested_native_values) is not bool or (inspect_nested_native_values and not inspect_verified_native_values):
            raise c.ProbeFailure('invalid_nested_native_values_flag')
        inspect_attribute_salt_code = config.get('inspect_attribute_salt_code', False)
        if type(inspect_attribute_salt_code) is not bool or (inspect_attribute_salt_code and not inspect_nested_native_values):
            raise c.ProbeFailure('invalid_attribute_salt_code_flag')
        decode_attribute_values = config.get('decode_attribute_values', False)
        if type(decode_attribute_values) is not bool or (decode_attribute_values and not inspect_attribute_salt_code):
            raise c.ProbeFailure('invalid_decode_attribute_values_flag')
        inspect_scene_boss_bits = config.get('inspect_scene_boss_bits', False)
        if type(inspect_scene_boss_bits) is not bool or (inspect_scene_boss_bits and not decode_attribute_values):
            raise c.ProbeFailure('invalid_scene_boss_bits_flag')
        r['decode_attribute_values'] = decode_attribute_values
        r['inspect_attribute_salt_code'] = inspect_attribute_salt_code
        r['inspect_nested_native_values'] = inspect_nested_native_values
        r['inspect_verified_native_values'] = inspect_verified_native_values
        r['inspect_property_key_buckets'] = inspect_property_key_buckets
        r['inspect_property_hash'] = inspect_property_hash
        r['inspect_map_index_code'] = inspect_map_index_code
        r['inspect_area_map_backing'] = inspect_area_map_backing
        r['inspect_area_map_lookup'] = inspect_area_map_lookup
        r['inspect_area_map_native'] = inspect_area_map_native
        r['inspect_area_property_gc_object'] = inspect_area_property_gc_object
        r['inspect_area_property_roots'] = inspect_area_property_roots
        r['inspect_area_native_binding'] = inspect_area_native_binding
        r['inspect_area_adapter_leaves'] = inspect_area_adapter_leaves
        r['inspect_area_prop_followup'] = inspect_area_prop_followup
        r['inspect_area_prop_code'] = inspect_area_prop_code
        r['inspect_server_area_metadata'] = inspect_server_area_metadata
        r['inspect_server_property_dispatch'] = inspect_server_property_dispatch
        r['inspect_server_property_schema'] = inspect_server_property_schema
        r['inspect_runtime_routes'] = inspect_runtime_routes
        r['inspect_property_metadata'] = inspect_property_metadata
        r['inspect_named_roots'] = inspect_named_roots
        r['selected_pve_sid'] = expected_sid
        if pid != config['game_pid'] or hashlib.sha256(pe.data).hexdigest() != plan['selected_image_sha256']:
            raise c.ProbeFailure('unlocked_preflight_static_identity')
        api = api or c.common.ExactWindowsReadOnly()
        r["preflight_stage"] = "process_identity"
        handle = c.playerloc.attach(pid, root, pe, api, r)
        if identity.creation_ticks(api, handle) != config['game_creation_native_utc_ticks']:
            raise c.ProbeFailure('unlocked_preflight_pid_creation_changed')
        image = api.image_path(handle)
        if c.common.ntpath.normcase(c.common.ntpath.normpath(image)) != c.common.ntpath.normcase(c.common.ntpath.normpath(str(pe.path))):
            raise c.ProbeFailure('path_identity')
        base = api.main_module(handle, image)
        s = Session(api, handle, r)
        r["named_lookup_limits"] = {"maximum_read_calls": s.max_calls, "maximum_read_bytes": s.max_bytes}
        r["preflight_stage"] = "header_and_code_identity"
        if c.playerloc.parse_pe_header(s.read(base, 4096))['page_sha256'] != c.common.EXPECTED_HEADER_SHA:
            raise c.ProbeFailure('header_identity')
        r['live_code_anchors'] = identity.verify_live_anchors(s, base, plan)
        if inspect_property_metadata:
            from pve_npc_named_roots import verify_property_live_anchors
            r['property_live_code_anchors'] = verify_property_live_anchors(s, base)
        r["preflight_stage"] = "current_actor_identity"
        ctx = w.inspect_current(s, base, pe, config.get('expected_entity_id', a.EXPECTED_ENTITY))
        r["preflight_stage"] = "scene_and_property_validation"
        r['scene_preflight'] = {}
        r['context'] = inspect_scene(s, ctx, r['scene_preflight'], expected_sid=expected_sid, inspect_named_roots=inspect_named_roots, inspect_property_metadata=inspect_property_metadata, runtime_route_specs=runtime_route_specs)
        r['phase_reads']={'scene_discovery':{key:r[key] for key in ('read_calls_attempted','requested_bytes')}}
        if inspect_runtime_routes:
            from pve_npc_runtime_routes import read_manager_metadata
            schema_options = {'inspect_server_property_schema': True} if inspect_server_property_schema else {}
            if inspect_server_property_dispatch:
                schema_options['inspect_server_property_dispatch'] = True
            if inspect_server_area_metadata:
                schema_options['inspect_server_area_metadata'] = True
            selected_candidates=r['context']['npc_discovery']['candidates']
            selected_npc_entity_id=config.get('selected_npc_entity_id')
            if selected_npc_entity_id is not None:
                if not isinstance(selected_npc_entity_id,str) or not 1<=len(selected_npc_entity_id)<=64 or not inspect_area_map_native:
                    raise c.ProbeFailure('invalid_selected_npc_entity_id')
                selected_candidates=[v for v in selected_candidates if v['entity_id']==selected_npc_entity_id]
                if len(selected_candidates)!=1:raise c.ProbeFailure('selected_npc_not_in_current_scene')
                r['selected_npc_entity_id']=selected_npc_entity_id
            elif inspect_area_map_native:selected_candidates=selected_candidates[:1]
            r['manager_metadata'] = read_manager_metadata(s, ctx, base, pe.image_size, selected_candidates, **schema_options)
            if inspect_area_prop_code:
                from pve_npc_property_schema import read_area_prop_code
                r['area_prop_native_binding'] = read_area_prop_code(s, r['manager_metadata'], base, pe)
                if inspect_area_prop_followup:
                    from pve_npc_property_schema import read_area_prop_followup_code
                    r['area_prop_followup_code']=read_area_prop_followup_code(s,r['area_prop_native_binding'],base,pe)
                    if inspect_area_adapter_leaves:
                        from pve_npc_property_schema import read_area_adapter_leaf_code
                        r['area_adapter_leaf_code']=read_area_adapter_leaf_code(s,r['area_prop_followup_code'],base,pe)
                        if inspect_area_native_binding:
                            from pve_npc_property_schema import read_area_native_binding
                            r['area_native_binding']=read_area_native_binding(s,ctx,r['manager_metadata'],r['area_adapter_leaf_code'],base,pe)
                            if inspect_area_property_roots:
                                from pve_npc_property_schema import read_area_property_roots
                                r['area_property_roots']=read_area_property_roots(s,ctx,r['manager_metadata'],r['area_native_binding'],base,pe.image_size,gc_object_proof=r['area_adapter_leaf_code'] if inspect_area_property_gc_object else None,inspect_map_native=inspect_area_map_native)
            if inspect_area_map_lookup:
                from pve_npc_property_schema import read_area_map_lookup_code
                r['area_map_lookup_code']=read_area_map_lookup_code(s,r['area_property_roots'],base,pe)
                if inspect_area_map_backing:
                    from pve_npc_property_schema import read_area_property_roots
                    r['area_property_roots']=read_area_property_roots(s,ctx,r['manager_metadata'],r['area_native_binding'],base,pe.image_size,gc_object_proof=r['area_adapter_leaf_code'],inspect_map_native=True,map_dispatch_proof=r['area_map_lookup_code'])
            if inspect_map_index_code:
                from pve_npc_property_schema import read_map_index_code
                r['map_index_code']=read_map_index_code(s,r['area_property_roots'],r['area_map_lookup_code'],base,pe)
            if inspect_property_hash:
                from pve_npc_property_schema import read_property_key_hash_code,read_area_property_roots
                r['property_key_hash_code']=read_property_key_hash_code(s,r['area_map_lookup_code'],base,pe)
                r['area_property_roots']=read_area_property_roots(s,ctx,r['manager_metadata'],r['area_native_binding'],base,pe.image_size,gc_object_proof=r['area_adapter_leaf_code'],inspect_map_native=True,map_dispatch_proof=r['area_map_lookup_code'],hash_code_proof=r['property_key_hash_code'],inspect_bucket_keys=inspect_property_key_buckets,read_verified_values=inspect_verified_native_values,inspect_nested_values=inspect_nested_native_values)
            if inspect_attribute_salt_code:
                from pve_npc_attribute_semantics import read_attribute_salt_binding
                r['attribute_salt_binding']=read_attribute_salt_binding(s,ctx,base,pe)
                if decode_attribute_values:
                    from pve_npc_attribute_semantics import verify_runtime_attr_get,decode_current_npc_attributes
                    r['attribute_get_runtime']=verify_runtime_attr_get(s,ctx,r['manager_metadata'],base,pe)
                    r['decoded_npc_attributes']=decode_current_npc_attributes(r['area_property_roots'],r['attribute_salt_binding'],r['attribute_get_runtime'])
                    if inspect_scene_boss_bits:
                        from pve_npc_attribute_semantics import read_current_scene_boss_bits
                        r['phase_reads']['before_scene_boss_tags']={key:r[key] for key in ('read_calls_attempted','requested_bytes')}
                        r['preflight_stage']='scene_boss_tag_validation'
                        r['scene_boss_bits']=read_current_scene_boss_bits(s,ctx,r['context']['npc_discovery']['candidates'],r['attribute_get_runtime'])
                        r['phase_reads']['after_scene_boss_tags']={key:r[key] for key in ('read_calls_attempted','requested_bytes')}
            if inspect_area_prop_upvalue_type:
                from pve_npc_property_schema import read_area_prop_upvalue_type
                r['area_prop_upvalue_metadata']=read_area_prop_upvalue_type(s,ctx,r['manager_metadata'],base)
            current_space = a.optional(s, ctx['game_globals'], 'space', ctx['seed'])
            if w.scalar(s, a.optional(s, current_space, 'dungeon_sid', ctx['seed'])) != expected_sid or w.scalar(s, a.optional(s, current_space, '_space_id', ctx['seed'])) != r['context']['space_id']:
                raise c.ProbeFailure('npc_manager_scene_changed')
        r['status'] = SUCCESS
        if config.get('inspect_live_boss_sample') is True:
            r["preflight_stage"] = "live_boss_sample"
            selected_boss=select_verified_live_boss(r,decode_attribute_values=decode_attribute_values,inspect_scene_boss_bits=inspect_scene_boss_bits,require_unique=config.get('require_unique_scene_boss') is True)
            from pve_npc_attribute_semantics import read_live_boss_sample
            r['live_boss_sample']=read_live_boss_sample(s,ctx,base,selected_id=selected_boss,
                 expected_scene=r['context']['space_id'],expected_sid=expected_sid,inspect_death_contract=inspect_boss_death_contract)
        r['phase_reads']['after_live_boss_sample']={key:r[key] for key in ('read_calls_attempted','requested_bytes')}
        if on_verified is not None:
            r["preflight_stage"] = "verified_observer"
            if r.get('live_boss_sample',{}).get('boss_identity_verified') is not True:raise c.ProbeFailure('live_callback_requires_verified_sample')
            r['live_watch']=on_verified(api,handle,base,pe,ctx,r)
    except c.ProbeFailure as exc:
        r.update(status='stopped_on_failure', failed_operation=exc.operation,
                 win32_error=exc.code, error_detail=exc.detail)
    except Exception as exc:
        r.update(status='unexpected_error_no_retry', error_type=type(exc).__name__, error_detail=str(exc))
    finally:
        if handle is not None:
            try:
                api.close(handle)
                r['handle_closed'] = True
            except Exception as exc:
                r.update(status='stopped_on_failure', handle_close_error=str(exc))
    return r

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pid', type=int, required=True)
    p.add_argument('--game-root', required=True)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    config = json.loads((args.out.parent / 'launch_config.json').read_text('utf-8-sig'))
    plan = identity.load_plan()
    pe = c.common.PE(Path(args.game_root) / 'Engine/Binaries/Win64r/yysls.exe')
    result = execute_once(args.pid, args.game_root,
                          probe_fn=lambda pid, root: collect(pid, root, pe, config, plan))
    result['scope'] = 'Own debug disabled; ONE unlocked explicitly selected SID24 or SID25 entity-candidate preflight; no combat cache, locked target, writes, hooks, injection, game calls or retry.'
    with args.out.open('x', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
    print(json.dumps({'status': result['status'], 'handle_closed': (result.get('game_probe') or {}).get('handle_closed')}, ensure_ascii=False))
    return 0 if result['status'] == SUCCESS else 2

if __name__ == '__main__':
    raise SystemExit(main())
