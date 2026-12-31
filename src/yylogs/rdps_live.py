"""Incremental live preview of the same hit-credit model, outside the UI thread."""
from collections import defaultdict
from datetime import datetime
import math
from yylogs.rdps_model import (MODEL, accept_buff_duration, finite, hit_credit, lifetime_seconds,
                              policy, renews_expired, same_effect_family, school)
from yylogs.damage_kinds import event_kind


def seconds(stamp):
    return datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()


class LiveRd:
    def __init__(self):
        self.key=None;self.buffs={};self.attributes={};self.weak={};self.given=defaultdict(float);self.taken=defaultdict(float)
        self.target_key = None
        self.hits=0;self.last_publish=-math.inf;self.incomplete=False
        self.schools=defaultdict(set)
        self.retired=set()
        self.expired={}

    def consume(self,update):
        stamp,clock=update['stamp'],update.get('clock') or {}
        session=(stamp.get('source') or {}).get('sessionId')
        key=(session,clock.get('startObservedAt'))
        at=seconds(stamp['observedAt'])
        order=(at,stamp.get('transportRecordOrdinal') or 0)
        if key!=self.key:
            self.key=key;self.given.clear();self.taken.clear();self.hits=0;self.last_publish=-math.inf
            self.target_key = None
            self.schools.clear()
            # Replicated effects and target attributes can precede the pull.
            if self.key[0]!=getattr(self,'session',None):
                self.buffs.clear();self.attributes.clear();self.weak.clear();self.retired.clear();self.expired.clear();self.incomplete=False
            self.session=session
        targets = tuple(sorted(set(update.get('bossIds', []))))
        if targets != self.target_key:
            # A larger NPC can appear after the pull. Its preview starts a new
            # target window; never carry credits from the previous NPC across.
            if self.target_key:self.incomplete = True
            self.target_key = targets
            self.given.clear();self.taken.clear();self.hits=0;self.last_publish=-math.inf
            self.schools.clear()
        for row in update.get('encounters',[]):
            actor=row.get('actorHash')
            if row.get('kind')=='rd-attribute':
                state=self.attributes.setdefault(actor,{})
                field=row.get('attribute')
                if row.get('invalidated'):state.clear()
                elif field in ('W_DEF','W_ATK_PEN_RDC') and row.get('initial') and row.get('available'):
                    state['baseDefense' if field=='W_DEF' else 'baseResistance']=row['value']
                elif field in tuple('PRO_DEF_'+c for c in 'ABCDE'):
                    props=state.setdefault('attributeResistanceWithEffects',{})
                    if row.get('available'):props[field[-1]]=row['value']
                    else:props.pop(field[-1],None)
            elif row.get('kind')=='target-qi-state':self.weak[row.get('targetActorHash')]=row.get('weak')
            elif row.get('kind')=='encounter-space-reset':
                self.buffs.clear();self.attributes.clear();self.weak.clear();self.retired.clear();self.expired.clear()
        for row in update.get('buffs',[]):
            target,kind=row.get('targetActorHash'),row.get('kind')
            if kind=='invalidation':
                self.buffs={k:v for k,v in self.buffs.items() if target is not None and k[0]!=target}
                self.incomplete=True
                continue
            rule=policy()['rules'].get(str(row.get('buffNo')), {})
            if not rule and str(row.get('buffNo')) not in policy()['personal_rules']:continue
            if rule.get('maxObservedDurationSeconds') and row.get('initial'):continue
            key_buff=(target,row.get('buffInstanceHash') or str(row.get('buffNo')))
            prior=self.buffs.get(key_buff)
            if kind in ('remove_candidate','remove','scope_lost','unavailable'):
                self.buffs.pop(key_buff,None);continue
            if kind not in ('apply_candidate','snapshot','update','field_patch'):continue
            if not accept_buff_duration(rule,row.get('durationSeconds')):continue
            if key_buff in self.retired and kind not in ('snapshot','apply_candidate'):continue
            self.retired.discard(key_buff)
            if prior is None and key_buff in self.expired:
                if not renews_expired(row,self.expired[key_buff],rule):continue
                self.expired.pop(key_buff)
            duration=lifetime_seconds(rule,row.get('durationSeconds'))
            refresh=not prior or kind=='apply_candidate' or any(row.get(k)!=prior.get(k) for k in ('rawStartTimestamp','durationSeconds'))
            if rule.get('maxObservedDurationSeconds') and prior and any(
                    row.get(k)!=prior.get(k) for k in ('charge_level','sourceActorHash')):refresh=True
            if prior and prior.get('_expires',math.inf)<=at and not refresh:
                self.expired[key_buff]=self.buffs.pop(key_buff);continue
            if kind=='apply_candidate' or row.get('sourceChanged'):
                for k,v in list(self.buffs.items()):
                    if k!=key_buff and k[0]==target and same_effect_family(v,row) and v.get('_order',(v['_at'],0))<order:
                        self.buffs.pop(k)
                        self.retired.add(k)
            e={**(prior or {}),**row,'_at':at,'_order':order}
            if finite(duration):
                if duration<=0:self.buffs.pop(key_buff,None);continue
                if refresh:e['_expires']=at+duration
            e['ambiguousStackOwner']=bool(prior and prior.get('ambiguousStackOwner') and not refresh) or bool(
                row.get('sourceChanged') and rule.get('maxStacks',1)>1 and (row.get('charge_level') or 0)>1)
            self.buffs[key_buff]=e
        start=clock.get('startObservedAt')
        for row in update.get('damage',[]):
            if not start or at<seconds(start):continue
            if clock.get('endObservedAt') and at>=seconds(clock['endObservedAt']):continue
            source,target=row.get('sourceActorHash'),row.get('targetActorHash')
            if not source or source==target:continue
            # Only a classified NPC target can receive damage contribution.
            if target not in update.get('bossIds',[]):continue
            if event_kind({'calcpoint_id':row.get('rawCalcpointId')})[0]!='damage':continue
            resolved=school(row.get('rawSkillId'),row.get('rawCalcpointId'),
                            row.get('rawKungfuId'))
            if resolved.get('style'):
                self.schools[source].add(resolved['style'])
            fixed=next(iter(self.schools[source])) if len(self.schools[source])==1 else None
            effects=[]
            for k,v in list(self.buffs.items()):
                if v.get('_expires',math.inf)<=at:self.expired[k]=self.buffs.pop(k);continue
                if k[0] in (source,target):effects.append(v)
            result=hit_credit(row['amount'],source,target,effects,attributes=self.attributes.get(target),
                              weak=self.weak.get(target),skill=row.get('rawSkillId'),calcpoint=row.get('rawCalcpointId'),
                              kungfu=row.get('rawKungfuId'),style=resolved.get('style') or fixed)
            self.hits+=1
            for e in result['credit']:
                self.given[e['providerId']]+=e['creditedDamage']
                self.taken[e['beneficiaryId']]+=e['creditedDamage']
        if not start or at-self.last_publish<.5:return None
        self.last_publish=at
        return {'model':MODEL,'sessionId':session,'startObservedAt':start,'observedAt':stamp['observedAt'],
                'givenDamage':dict(self.given),'takenDamage':dict(self.taken),'consideredHits':self.hits,'partial':True,
                'historyIncomplete':self.incomplete,'status':'estimated' if self.hits else 'unavailable'}
