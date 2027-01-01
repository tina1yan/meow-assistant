"""Exact, separately evidenced training-scene diagnostic; never a global SID -1 allowance.
This identifies nearby NPC candidates, not the dummy or final damage semantics.
"""
from pathlib import Path
import hashlib,json
import pve_client_sync_snapshots as snapshots
import pve_unlocked_candidates as candidates
import watch_readonly_pve_target_buffs as actor_classes

a=snapshots.a
w=snapshots.w
c=snapshots.c
SUPPORTED_TRAINING_SPACE_NO=24029
SUPPORTED_TRAINING_SPACE_NOS=(24029,240291)
EXPECTED_OWN_ENTITY='Z9Xg31HEorF1MrYP'

def validate_training_scope(spec):
    if not isinstance(spec,dict) or spec.get('kind')!='training_dummy_probe':
        raise ValueError('training_scope_kind')
    if type(spec.get('dungeon_sid')) is not int or spec['dungeon_sid']!=-1:
        raise ValueError('training_scope_sid')
    if type(spec.get('space_no')) is not int or spec['space_no'] not in SUPPORTED_TRAINING_SPACE_NOS:
        raise ValueError('training_scope_space_no')
    if not isinstance(spec.get('scene_id'),str) or not spec['scene_id'] or spec.get('own_entity_id')!=EXPECTED_OWN_ENTITY:
        raise ValueError('training_scope_scene_or_actor')
    rows=spec.get('npc_candidates')
    if not isinstance(rows,list) or not 1<=len(rows)<=2:
        raise ValueError('training_scope_npc_bound')
    seen=set()
    for row in rows:
        if (not isinstance(row,dict) or not isinstance(row.get('entity_id'),str) or not row['entity_id']
            or row['entity_id']==EXPECTED_OWN_ENTITY or row['entity_id'] in seen
            or type(row.get('npc_no')) is not int or row['npc_no']<=0):
            raise ValueError('training_scope_npc_identity')
        seen.add(row['entity_id'])
    evidence=spec.get('scene_evidence',{})
    raw=Path(evidence['path']).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=evidence.get('sha256'):
        raise ValueError('training_scene_evidence_changed')
    saved=json.loads(raw)
    game=saved.get('game_probe',{});ctx=game.get('context',{})
    scene=ctx.get('scene',{})
    if (saved.get('injection_or_hook') is not False or game.get('handle_closed') is not True
        or game.get('target_writes') is not False or game.get('injection_or_hook') is not False
        or game.get('status')!='own_skill_metadata_observed_not_skill_capture'
        or ctx.get('own_entity_id')!=EXPECTED_OWN_ENTITY
        or scene.get('dungeon_sid')!=spec['dungeon_sid'] or scene.get('_space_no')!=spec['space_no']
        or scene.get('_space_id')!=spec['scene_id'] or ctx.get('registry_inspection_complete') is not True):
        raise ValueError('training_scene_evidence_scope')
    for row in rows:
        match=next((x for x in ctx.get('entities',[]) if x.get('entity_id')==row['entity_id']),None)
        if not match or 'Npc' not in match.get('class_names',[]) or match.get('named_metadata',{}).get('npc_no')!=row['npc_no']:
            raise ValueError('training_scene_evidence_npc')
    participants=spec.get('participant_scope')
    if spec['space_no']==240291 and participants is None:
        raise ValueError('shared_training_requires_exact_participants')
    if participants is not None:
        if not isinstance(participants,dict) or participants.get('kind')!='two_player_training_probe':
            raise ValueError('training_participant_kind')
        ids=participants.get('source_entity_ids')
        if (not isinstance(ids,list) or len(ids)!=2 or any(not isinstance(x,str) or not x for x in ids)
            or len(set(ids))!=2 or EXPECTED_OWN_ENTITY not in ids or seen.intersection(ids)):
            raise ValueError('training_participant_identities')
        for eid in ids:
            match=next((x for x in ctx.get('entities',[]) if x.get('entity_id')==eid),None)
            names=(match or {}).get('class_names',[])
            expected='PlayerAvatar' if eid==EXPECTED_OWN_ENTITY else 'Avatar'
            if expected not in names or 'Npc' in names:
                raise ValueError('training_participant_evidence')
    visual=spec.get('visual_evidence',{})
    if visual.get('reviewed_as')!='training_settings_and_visible_dummy':
        raise ValueError('training_visual_confirmation_missing')
    if hashlib.sha256(Path(visual['path']).read_bytes()).hexdigest()!=visual.get('sha256'):
        raise ValueError('training_visual_evidence_changed')
    return spec

def scene(s,ctx,training_scope=None):
    if training_scope is None:return snapshots.scene(s,ctx)
    spec=validate_training_scope(training_scope);seed=ctx['seed']
    if ctx['entity_id']!=spec['own_entity_id']:raise c.ProbeFailure('training_actor_changed')
    space=a.optional(s,ctx['game_globals'],'space',seed)
    def scalar(obj,key):return w.scalar(s,a.optional(s,obj,key,seed))
    sid=scalar(space,'dungeon_sid');scene_id=scalar(space,'_space_id')
    if sid!=spec['dungeon_sid'] or type(sid) is not int or scene_id!=spec['scene_id'] or scalar(space,'_space_no')!=spec['space_no']:
        raise c.ProbeFailure('outside_exact_training_scene')
    registry=dict(candidates.registry_entries(s,a.optional(s,space,'_entities',seed)))
    for row in spec['npc_candidates']:
        obj=registry.get(row['entity_id'])
        if obj is None or 'Npc' not in actor_classes.class_names(s,obj) or scalar(obj,'id')!=row['entity_id'] or scalar(obj,'npc_no')!=row['npc_no']:
            raise c.ProbeFailure('training_npc_identity_changed')
    for eid in (spec.get('participant_scope') or {}).get('source_entity_ids',[]):
        obj=registry.get(eid)
        expected='PlayerAvatar' if eid==EXPECTED_OWN_ENTITY else 'Avatar'
        if obj is None or scalar(obj,'id')!=eid or expected not in actor_classes.class_names(s,obj):
            raise c.ProbeFailure('training_participant_identity_changed')
    if (a.optional(s,ctx['game_globals'],'space',seed)!=space or scalar(space,'_space_id')!=scene_id
        or scalar(space,'dungeon_sid')!=sid or scalar(space,'_space_no')!=spec['space_no']):
        raise c.ProbeFailure('training_scene_changed_during_check')
    return space,sid,scene_id
