"""Bounded Boss status sampler using the already verified same-scene Boss ID.

No attachment, scanning, game calls, code changes, or new Hook. Snapshot-only:
short effects and multiple refreshes between samples can be missed.
"""
import json
from pathlib import Path
import time
from yylogs.boss_debuff_timeline import SCHEMA
from yylogs.manual_recording import atomic_json
from pve_buff_native_fields import SNAPSHOT_DATA_RACES


MAX_SAMPLES=1300
SAMPLE_CALLS=16000
SAMPLE_BYTES=1024*1024
# Retain the previous session-wide limits while giving dense snapshots room.
SESSION_CALLS=MAX_SAMPLES*4000
SESSION_BYTES=MAX_SAMPLES*256*1024
# A complete native Buff snapshot can take longer while the Boss is alive.
# Keep the per-sample call/byte caps; only allow the bounded read more time to
# finish so a timeout is a real unavailable interval rather than a fake removal.
SAMPLE_SECONDS=0.75

class BoundedBuffRead:
    """Separate budget inside the existing read handle; never widen HP limits."""
    def __init__(self,session,remaining):
        self.session=session;self.remaining=remaining;self.calls=0;self.bytes=0
        self.deadline=time.monotonic()+SAMPLE_SECONDS
    def __getattr__(self,name):
        value=getattr(self.session,name)
        if callable(value) and getattr(value,'__self__',None) is self.session:
            return value.__func__.__get__(self,type(self))
        return value
    def read(self,address,size):
        if self.remaining['calls']<=0 or self.remaining['bytes']<size:
            raise ValueError('boss_debuff_read_budget')
        if time.monotonic()>self.deadline:
            raise ValueError('boss_debuff_sample_deadline')
        if self.calls>=SAMPLE_CALLS or self.bytes+size>SAMPLE_BYTES:
            raise ValueError('boss_debuff_sample_read_budget')
        self.calls+=1;self.bytes+=size;self.remaining['calls']-=1;self.remaining['bytes']-=size
        return self.session.read(address,size)


def sample_boss_status(s, ctx, *, scene_id, dungeon_sid, target_id, image_base=None, pe=None):
    import inspect_readonly_pve_attribution as a
    from watch_readonly_pve_target_buffs import scalar_field, class_names
    seed = ctx['seed']
    space = a.optional(s,ctx['game_globals'],'space',seed)
    if scalar_field(s,space,'_space_id',seed) != scene_id or scalar_field(s,space,'dungeon_sid',seed) != dungeon_sid:
        raise ValueError('boss_debuff_scene_changed')
    entities = a.optional(s,space,'_entities',seed)
    target = a.optional(s,entities,target_id,seed)
    if scalar_field(s,target,'id',seed) != target_id or 'Npc' not in class_names(s,target):
        raise ValueError('boss_debuff_verified_target_missing')
    bag = a.optional(s,target,'_buffs',seed)
    # Missing is unavailable, not an empty collection or proof of removal.
    if not a.exists(bag):
        raise ValueError('boss_debuff_bag_unavailable')
    items = a.buff_objects(s,bag)
    initial = dict(items)
    if len(initial) != len(items):
        raise ValueError('boss_debuff_duplicate_map_key')
    buffs = []
    issues = []
    for key,obj in items:
        try:
            item = _read_boss_buff(s,obj,key,seed,target_id,image_base,pe)
            buffs.append(item)
        except Exception as exc:
            # Isolate only known per-item concurrent identity failures. Code,
            # schema, scope and budget failures still invalidate the whole read.
            reason=getattr(exc,'operation',None) or str(exc)
            if reason not in ITEM_TRANSIENT_ERRORS:
                raise
            issues.append({'buff_key':key,'reason':reason,
                           'failure_domain':'item_data_consistency',
                           'recoverable_next_scheduled_sample':True,
                           **getattr(exc,'details',{})})
    # Real scene/recipient changes are never an inventory race or valid data.
    if (a.optional(s,ctx['game_globals'],'space',seed) != space or
        scalar_field(s,space,'_space_id',seed) != scene_id or
        scalar_field(s,space,'dungeon_sid',seed) != dungeon_sid or
        a.optional(s,space,'_entities',seed) != entities or
        a.optional(s,entities,target_id,seed) != target or
        scalar_field(s,target,'id',seed) != target_id):
        raise ValueError('boss_debuff_target_scope_changed_during_read')
    if a.optional(s,target,'_buffs',seed) != bag:
        raise ValueError('boss_debuff_bag_changed_during_read')
    final_items = a.buff_objects(s,bag)
    final = dict(final_items)
    if len(final) != len(final_items):
        raise ValueError('boss_debuff_duplicate_map_key')
    # Key->object equality, not enumeration order. A removal/replacement must
    # not retain a stale object; unrelated verified records need not be lost.
    kept = []
    for item in buffs:
        key = item['buff_key']
        if key in final and final[key] == initial[key]:
            kept.append(item)
        else:
            issues.append({'buff_key':key,'reason':'boss_debuff_item_removed_or_replaced'})
    if final != initial:
        issues.append({'reason':'boss_debuff_inventory_changed_during_read',
                       'initial_count':len(initial),'final_count':len(final)})
    return BossStatusSnapshot(kept, issues=issues,
                              initial_count=len(initial),final_count=len(final))


ITEM_TRANSIENT_ERRORS = frozenset((
    'boss_debuff_owner_mismatch',
    'boss_debuff_identity_changed_during_read',
    'boss_debuff_identity_changed_after_native_read',
    'boss_debuff_native_identity_mismatch',
)) | SNAPSHOT_DATA_RACES


class BossStatusSnapshot(list):
    """List-compatible result, with explicit incomplete-inventory evidence."""
    def __init__(self,items,*,issues,initial_count,final_count):
        super().__init__(items)
        self.issues=issues
        self.complete=not issues
        self.inventory_counts={'initial':initial_count,'final':final_count,'retained':len(items)}


class BossBuffItemUnavailable(ValueError):
    def __init__(self,reason,**details):
        super().__init__(reason)
        self.details=details


def _read_boss_buff(s,obj,key,seed,target_id,image_base,pe):
    import inspect_readonly_pve_attribution as a
    from watch_readonly_pve_target_buffs import scalar_field
    def identity():
        return {field:scalar_field(s,obj,field,seed) for field in ('id','buff_no','owner_id','fromer_id')}
    fields = identity()
    if fields['owner_id'] != target_id:
        # owner is recipient, NOT caster. Keep the failing value as evidence,
        # never attach this item to the Boss or infer who supplied its damage.
        raise BossBuffItemUnavailable('boss_debuff_owner_mismatch',
            observed_owner_id=fields['owner_id'],expected_owner_id=target_id,
            instance_id=fields['id'],buff_no=fields['buff_no'])
    sysdata = a.optional(s,obj,'_sys_data',seed)
    estimate = scalar_field(s,sysdata,'buff_estimate',seed)
    payload = a.optional(s,obj,'_server_buff',seed)
    state = {}
    if fields != identity():
        raise ValueError('boss_debuff_identity_changed_during_read')
    native = None
    if type(estimate) is int and estimate == 2:
        if image_base is None or pe is None:
            raise ValueError('boss_debuff_native_proof_unavailable')
        from pve_buff_native_fields import read_fields
        native = read_fields(s,payload,seed,image_base,pe,recipient_verified=True)
        decoded = native.get('fields',{})
        if decoded.get('No') != fields['buff_no'] or str(decoded.get('ID')) != str(fields['id']):
            raise ValueError('boss_debuff_native_identity_mismatch')
        state = {field:decoded.get(field) for field in ('level','duration','start_ts','charge_level','skill_id')}
    if fields != identity():
        raise ValueError('boss_debuff_identity_changed_after_native_read')
    source = native.get('source_entity_id') if native else fields['fromer_id']
    wrapper_source = fields['fromer_id'] if isinstance(fields['fromer_id'],str) and fields['fromer_id'].strip() else None
    source_conflict = bool(native and source and wrapper_source and source != wrapper_source)
    if source_conflict:source = None
    if not isinstance(source,str) or not source.strip():source = None
    return {'instance_id':fields['id'],'buff_no':fields['buff_no'],
            'owner_id':fields['owner_id'],'source_entity_id':source,
            'source_status':'conflicting_reports' if source_conflict else ('reported_unverified' if source else 'unknown'),
            'source_evidence':{'wrapper_fromer_id':wrapper_source,'native_fromid':native.get('source_entity_id') if native else None,'conflict':source_conflict},
            'buff_key':key,'sys_data':{'buff_estimate':estimate},'state':state,
            'state_fields_may_be_unavailable':native is None}


class BossDebuffJournal:
    def __init__(self,folder,scope,target_id,*,sampler=sample_boss_status,clock=time.time,manual_joint_capture=False):
        if type(manual_joint_capture) is not bool:raise ValueError('invalid_debuff_budget_mode')
        self.manual_joint_capture=manual_joint_capture
        self.folder=Path(folder);self.scope=dict(scope);self.target_id=target_id
        self.remaining={'calls':SESSION_CALLS,'bytes':SESSION_BYTES}
        self.sampler=sampler;self.clock=clock;self.sequence=0;self.disabled=False;self.closed=False
        self.terminal_reason=None;self.last_sample_status=None
        self.stream=(self.folder/'boss_debuff_observations.jsonl').open('x',encoding='utf-8')
        self.status('waiting_for_first_sample')
    def status(self,phase,**extra):
        atomic_json(self.folder/'boss_debuff_status.json',{'phase':phase,'sequence':self.sequence,
            'target_entity_id':self.target_id,'scene_id':self.scope['scene_id'],
            'target_lock_required':False,'sampled_interval_only':True,'exact_buff_events':False,
            'full_coverage_verified':False,'rdps_supported':False,'live_validation_pending':True,
            'terminal_reason':self.terminal_reason,'last_sample_status':self.last_sample_status,
            'read_budget':{'mode':'per_sample' if self.manual_joint_capture else 'finite_probe','maximum_samples':MAX_SAMPLES,'per_sample_calls':SAMPLE_CALLS,'per_sample_bytes':SAMPLE_BYTES,'per_sample_seconds':SAMPLE_SECONDS,'remaining_calls':self.remaining['calls'],'remaining_bytes':self.remaining['bytes']},**extra})
    def observe(self,s,ctx,*,image_base=None,pe=None):
        if self.disabled or self.closed:return
        self.sequence+=1
        started=self.clock()*1000
        sample_started=time.monotonic()
        row={'schema':SCHEMA,'sequence':self.sequence,'scene_id':self.scope['scene_id'],
             'dungeon_sid':self.scope['dungeon_sid'],'target_entity_id':self.target_id,
             'own_entity_id':self.scope['own_entity_id'],'read_started_unix_ms':started,'status':'snapshot'}
        reader=None
        try:
            if self.sequence>MAX_SAMPLES:raise ValueError('boss_debuff_sample_budget')
            if self.manual_joint_capture:
                self.remaining={'calls':SAMPLE_CALLS,'bytes':SAMPLE_BYTES}
            reader=BoundedBuffRead(s,self.remaining) if self.sampler is sample_boss_status else s
            result=self.sampler(reader,ctx,scene_id=self.scope['scene_id'],
                dungeon_sid=self.scope['dungeon_sid'],target_id=self.target_id,image_base=image_base,pe=pe)
            row['buffs']=list(result)
            if isinstance(result,BossStatusSnapshot):
                row['inventory_complete']=result.complete
                row['inventory_counts']=result.inventory_counts
                row['item_issues']=result.issues
                if not result.complete:
                    row.update(status='partial_snapshot',reason='; '.join(dict.fromkeys(
                        issue['reason'] for issue in result.issues)),
                        recoverable_next_scheduled_sample=True)
        except Exception as exc:
            reason=getattr(exc,'operation',None) or str(exc)
            row.update(status='gap',reason=reason,buffs=[])
            # A concurrent map mutation is an unavailable interval, not proof
            # of mass removal. Resume only at the next scheduled observation,
            # with fresh scope checks; no immediate retry or reattachment.
            transient = reason in ('boss_debuff_scope_changed_during_read',
                'boss_debuff_bag_changed_during_read',
                'buff_map_changed_during_read','boss_debuff_identity_changed_during_read',
                'boss_debuff_identity_changed_after_native_read','buff_native_group_changed',
                'buff_native_string_changed','buff_native_path_changed',
                'native_named_property_value_changed','native_named_property_key_changed',
                'native_named_property_node_changed','native_named_property_bucket_changed',
                'native_named_property_group_changed','native_named_property_schema_changed',
                'area_map_get_binding_unstable',
                'boss_debuff_sample_deadline','boss_debuff_sample_read_budget',
                'Finite named-lookup budget exhausted; stop.') or (
                reason=='read_budget' and getattr(exc,'detail',None)==
                'Finite named-lookup budget exhausted; stop.')
            self.disabled=not transient
            if self.disabled:self.terminal_reason=reason
            row['recoverable_next_scheduled_sample']=transient
        if isinstance(reader,BoundedBuffRead):row['read_metrics']={'calls':reader.calls,'bytes':reader.bytes,
            'inner_call_limit':getattr(reader.session,'max_calls',None),
            'inner_byte_limit':getattr(reader.session,'max_bytes',None)}
        row['observed_unix_ms']=self.clock()*1000
        row.setdefault('read_metrics',{})['elapsed_ms']=round((time.monotonic()-sample_started)*1000,3)
        self.last_sample_status=row['status']
        self.stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n');self.stream.flush()
        self.status('unavailable' if self.disabled else ('partial_waiting_next_sample' if row['status']=='partial_snapshot' else ('gap_waiting_next_sample' if row['status']=='gap' else 'sampling')),error=row.get('reason'))
    def unavailable(self,reason):
        if self.disabled or self.closed:return
        self.sequence+=1;now=self.clock()*1000
        row={'schema':SCHEMA,'sequence':self.sequence,'scene_id':self.scope['scene_id'],
             'dungeon_sid':self.scope['dungeon_sid'],'target_entity_id':self.target_id,
             'own_entity_id':self.scope['own_entity_id'],'read_started_unix_ms':now,
             'observed_unix_ms':now,'status':'gap','reason':str(reason),'buffs':[],
             'recoverable_next_scheduled_sample':False}
        self.last_sample_status=row['status']
        self.stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n');self.stream.flush()
        self.disabled=True;self.terminal_reason=str(reason);self.status('unavailable',error=str(reason))
    def close(self):
        if self.closed:return
        self.stream.close();self.closed=True
        self.status('stopped',observation_failed=self.disabled)
