"""Exact statically evidenced detail path. No attach, getters, writes or scans.
Local space:get_space_data checks _local_space_data, then falls back to the
avatar:get_engine_space_data. The getter was subsequently compiler/runtime-prefix verified to return the
matching server avatar own field _engine_space_data; no getter execution needed.
server Space:get_space_data_entity returns dungeon_entity; that is NOT proof
that dungeon_entity is the get_engine_space_data backing store.
"""
from functools import lru_cache
from pathlib import Path
import json,hashlib
from yylogs.runtime_paths import evidence_path
import inspect_readonly_pve_attribution as a
import inspect_readonly_server_pve as server
import watch_readonly_pve_cache as w


class PlayerDetailSnapshot(server.PveSnapshot):
    """Only player records at combat_stat[entity] may expand named instances.
    Never recursively enumerate arbitrary custom objects or execute getters.
    Unresolved nested properties remain unresolved, not empty valid skill maps.
    """
    def __init__(self,s,seed):super().__init__(s);self.seed=seed
    def read(self,value,depth=0):
        if value.get('tag')==0x4c and depth==1:
            fields={}
            for key in ('combat_stat_detail','own_skill_counter','own_skill_detail'):
                item=a.optional(self.s,value,key,self.seed)
                if a.exists(item):fields[key]=super().read(item,depth+1)
            return fields if fields else {'unresolved_player_instance':True}
        return super().read(value,depth)


def lua_truthy(value):
    return a.exists(value) and not (value.get('type')=='boolean' and value.get('value') is False)


@lru_cache(maxsize=1)
def verify_engine_path_evidence():
    root=Path(__file__).resolve().parents[1]
    proof=json.loads((root/'logs_research/pve_engine_space_event_0356083817_20261024/getter_verification.json').read_text('utf-8'))
    if not proof.get('passed') or proof.get('operand_issues') or proof.get('method_binding')!=['get_engine_space_data'] or proof.get('raw_data_field')!='_engine_space_data':
        raise a.c.ProbeFailure('engine_detail_path_evidence')
    for key in ('static','runtime'):
        if hashlib.sha256(evidence_path(proof[key+'_file'],root).read_bytes()).hexdigest()!=proof[key+'_sha256']:
            raise a.c.ProbeFailure('engine_detail_path_evidence_hash')
    return True


def read_detail_root(s, root, seed, source):
    result={'source':source,
            'status':'detail_root_unavailable',
            'runtime_schema_verified':False,'fight_link_verified':False,
            'root_type':root,'detail_type':None,'fields':{}}
    if not a.exists(root):return result
    detail=a.optional(s,root,'dungeon_combat_stat_detail',seed)
    result['detail_type']=detail
    if not lua_truthy(detail):
        result['status']='detail_key_falsey_or_unavailable'
        return result
    result['fields']=read_detail_fields(s,detail,seed)
    result['status']='candidate_fields_unverified'
    # A coherent snapshot is not proof it belongs to the current encounter.
    return result


def read_detail_fields(s, detail, seed):
    fields={}
    # Never recursively serialize an instance descriptor and call it combat data.
    # Traverse exact named fields, then accept only validated snapshot containers.
    for key in ('time_cost','combat_stat'):
        value=a.optional(s,detail,key,seed)
        field={'value_type':value,'snapshot':None,'status':'missing_or_nil'}
        if a.exists(value):
            if key=='combat_stat':
                supported=value.get('type')=='table' or value.get('tag')==0x4a
                if supported:
                    field.update(snapshot=PlayerDetailSnapshot(s,seed).read(value),status='candidate_snapshot')
                else:field['status']='unresolved_property_backing_not_a_snapshot'
            elif value.get('type') in ('integer','number'):
                field.update(snapshot=w.scalar(s,value),status='candidate_scalar')
            else:field['status']='unsupported_time_cost_type'
        fields[key]=field
    return fields


def read_local_detail(s, space, seed):
    return read_detail_root(s,a.optional(s,space,'_local_space_data',seed),seed,
                            'G.space._local_space_data.dungeon_combat_stat_detail')


def read_engine_detail(s, server_player, seed):
    # Full getter binding/operands + runtime prefix independently verified.
    # Read raw own field, never execute get_engine_space_data.
    verify_engine_path_evidence()
    return read_detail_root(s,a.optional(s,server_player,'_engine_space_data',seed),seed,
                            'matching_server_player._engine_space_data.dungeon_combat_stat_detail')


def read_space_detail(s, space, server_player, seed):
    """Mirror verified get_space_data local-first semantics, without calls.
    Do not replace an existing local detail just because it has no skills.
    """
    local=read_local_detail(s,space,seed)
    roots={'local_space_data':local}
    if lua_truthy(local.get('detail_type') or {'type':'missing'}):
        return {'selected':local,'roots':roots,'engine_fallback_used':False}
    engine=read_engine_detail(s,server_player,seed)
    roots['engine_space_data']=engine
    return {'selected':engine,'roots':roots,'engine_fallback_used':True}


def read_cached_detail(s, ctx, types):
    """Separate on-demand STAT_DETAIL RPC reply from periodic STAT_TICK.
    The saved cache can be stale; shape alone never verifies current fight.
    Caller must already pass SID25/current own-avatar scope checks.
    """
    result={'source':'matching_server_player._dungeon_combat_stat_data[STAT_DETAIL]',
            'status':'detail_cache_unavailable','fields':{},
            'runtime_schema_verified':False,'fight_link_verified':False}
    cache=ctx['cache'];seed=ctx['seed']
    if not a.exists(cache):return result
    mode=a.optional(s,cache,'stat_type',seed)
    if mode.get('type')!='integer' or mode.get('value') not in types.values():
        raise a.c.ProbeFailure('detail_cache_stat_type_unverified')
    result['stat_type']=mode['value']
    if mode['value']!=types['STAT_DETAIL']:
        result['status']='not_stat_detail_no_skill_read'
        return result
    result['fields']=read_detail_fields(s,cache,seed)
    if a.optional(s,cache,'stat_type',seed)!=mode:
        raise a.c.ProbeFailure('detail_cache_stat_type_changed')
    result['status']='stat_detail_candidate_unverified'
    return result
