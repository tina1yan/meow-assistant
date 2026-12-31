"""Use only published, attributable numeric observations from the current pull."""
from __future__ import annotations
from math import isfinite
from collections import deque

def amount(value):
    return type(value) in (int,float) and isfinite(value) and 0<=value<=10**13

class Steady:
    """Short gaps never zero HP/qi. Never substitute one type for another."""
    def __init__(self):
        self.last=[None,None,None]
        self.scope=None

    def update(self,board,key,now):
        if self.scope!=key or board.get('finished'):
            self.last=[None,None,None]
            self.scope=key
        if board.get('finished'):return
        values=list(board.get('boss_resources') or (None,None,None))
        texts=list(board.get('boss_hp_numbers') or (None,None))
        labels=list(board.get('boss_estimates') or (False,False,False))
        for i in (0,2):
            if values[i] is not None:
                self.last[i]=(now,values[i],texts[0] if i==0 else board.get('boss_qi_recovery'),labels[i])
            elif self.last[i] and 0<=now-self.last[i][0]<=.45:
                _,values[i],extra,labels[i]=self.last[i]
                if i==0:texts[0]=extra
                elif extra and 'boss_qi_recovery' not in board:board['boss_qi_recovery']=extra
        board.update(boss_resources=tuple(values),boss_hp_numbers=tuple(texts),boss_estimates=tuple(labels))

class MiaoVitals:
    # Local calibration from ten-player, normal 妙算 only. A source-provided
    # percentage or maximum always wins. Do not use total team damage here:
    # it includes damage that never reached this boss's health.
    HP=282959211.6
    QI=1200.
    def __init__(self):
        self.actor=None
        self.bound=False
        self.start=0.
        self.first_hit=None
        self.lost=0.
        self.qi=None
        self.qi_high=0.
        self.depleted=None
        self.recovery_extra=0.
        self.baseline=None
        self.hits=deque(maxlen=26000)
        self.events=deque(maxlen=160)
        self.seen=set()
        self.order=deque()
        self.incomplete=False
        self.phase=None
        self.used=0.
        self.last_hurt=0.
        self.last_in=0.
        self.last_direct=None

    def bind(self,doc,buff,start):
        self.start=start
        rows=(doc.get('bossHealth') or {}).get('rows') or []
        boss_row=next((r for r in rows if isinstance(r,dict) and r.get('npcTemplateNo')==22800014 and r.get('available') is True),{})
        who=boss_row.get('actorHash')
        enc=doc.get('encounterIdentity') or {}
        if not who:
            who=next((r.get('actorHash') for r in enc.get('npcs') or [] if r.get('npcTemplateNo')==22800014),None)
        if not who and buff and (buff.get('source') or {}).get('sessionId')==(doc.get('source') or {}).get('sessionId'):
            who=buff.get('bossActor')
        if not isinstance(who,str) or not who or len(who)>160:return
        if any(row.get('idHash')==who for row in doc.get('actors') or []):return
        if self.actor and self.actor!=who:self.__init__();self.start=start
        self.actor=who
        self.bound=bool(boss_row)
        maximum=boss_row.get('maxHp') or (doc.get('bossResources') or {}).get('hpMax')
        if amount(maximum) and maximum>0:self.baseline=maximum

    def encounter(self,r,stamp):
        if not self.actor or r.get('targetActorHash')!=self.actor:return
        if r.get('kind') not in ('orphan-qi','target-qi-state'):return
        value=r.get('currentQi')
        if not amount(value) or r.get('reason'):return
        if self.qi and stamp<self.qi[0]:return
        if value>0:
            self.depleted=None
            self.recovery_extra=0.
        elif r.get('weak') is True and self.qi and self.qi[1]>0 and not r.get('initial'):
            self.depleted=stamp
            self.recovery_extra=0.
        self.qi=(stamp,value)
        self.qi_high=max(self.qi_high,value)

    def effect(self,r,stamp):
        if not self.actor or r.get('targetActorHash')!=self.actor:return
        kind=r.get('kind')
        no=str(r.get('buffNo'))
        if no in ('200172','200173') and self.depleted is not None:
            # The relevant stack may be updated while the boss is depleted.
            stacks=r.get('charge_level')
            if (kind in ('apply_candidate','update','field_patch','snapshot') and
                    self.depleted-.15<=stamp<=self.depleted+14 and amount(stacks)):
                self.recovery_extra=max(self.recovery_extra,.2*min(20 if no=='200172' else 10,stacks))
            return
        if no not in ('2050101','2050094','2050107','2050113','2050108','2050063'):return
        if kind not in ('snapshot','apply_candidate','remove_candidate','remove'):return
        off=kind in ('remove_candidate','remove')
        item=(stamp,no,off,kind=='snapshot')
        if self.events and item==self.events[-1]:return
        self.events.append(item)

    def damage(self,r,stamp):
        if not self.actor or r.get('targetActorHash')!=self.actor:return
        hurt=r.get('hurt')
        total=r.get('amount')
        if not amount(hurt) or not amount(total):return
        key=(r.get('transportRecordOrdinal'),r.get('sequence'),r.get('syncSubIndex'),stamp,r.get('sourceActorHash'),total,hurt)
        if key in self.seen:return
        if len(self.order)>=8192:self.seen.discard(self.order.popleft())
        self.seen.add(key);self.order.append(key)
        if self.first_hit is None:self.first_hit=stamp
        if hurt>0:
            self.lost+=hurt
            self.last_hurt=max(stamp,self.last_hurt)
        # The combat journal distinguishes absorbed hits from actual HP lost.
        if total>hurt:self.hits.append((stamp,total-hurt))

    def shield(self,now,normal,maximum):
        opened=None;delivered=None;expires=None;partial=False;kind=''
        for t,n,off,snap in self.events:
            if n in ('2050101','2050108'):
                if off:
                    if n==kind:opened=None;kind=''
                elif not opened or n!=kind:
                    opened=t;kind=n;delivered=expires=None;partial=snap
            elif n in ('2050094','2050107') and not off and opened and t>=opened and delivered is None:
                delivered=t;expires=t+30.
            elif n=='2050113' and off and delivered and t>=delivered:
                expires=min(t,expires)
        if not opened or not -.5<=now-opened<100:return None,False
        if self.last_hurt>opened+.5 and self.last_hurt>max((s for s,v in self.hits if s>=opened-.01),default=0)+.18:
            return None,False
        # An active effect is useful on its own. Do not invent a meter for
        # a different difficulty, a partial phase or the ingot shield.
        if not normal or not maximum or kind!='2050101' or partial or self.incomplete:return None,True
        capacity=maximum*.15
        drain=0.
        for stamp,absorbed in reversed(self.hits):
            if stamp<opened-.01:break
            drain+=absorbed*(1.7 if delivered and delivered<=stamp<expires else 1.)
        self.used=drain
        return max(.001,min(1.,1.-drain/capacity)),True

    def apply(self,board,doc,dungeon,now,scope):
        if not self.actor or board.get('finished'):return
        values=list(board.get('boss_resources') or (None,None,None))
        estimates=[False,False,False]
        roster=len(doc.get('actors') or [])
        late=(dungeon in (None,0) and roster==10 and 1190<=self.qi_high<=1200.1 and
              (doc.get('battleTimer') or {}).get('basis')=='server-battle-state')
        normal=dungeon==284 or late
        maximum=self.baseline or (self.HP if normal else None)
        if normal and values[2] in (None,0) and self.qi:
            idle=self.depleted is not None and self.qi[1]==0 and -.5<=now-self.depleted<=14.2
            if idle:
                # There are no additional qi samples in a 10–14 s break.
                # Never infer the return to full. Require a new positive sample.
                values[2]=0.
                if not board.get('boss_qi_recovery'):
                    duration=10.+self.recovery_extra
                    if now<self.depleted+duration:
                        board['boss_qi_recovery']=(self.depleted,duration)
                        estimates[2]=True
            elif values[2] is None and -.5<=now-self.qi[0]<6 and self.qi[1]<=self.QI+.1:
                values[2]=min(1.,self.qi[1]/self.QI);estimates[2]=True
        # Do not use an incomplete event stream as a full-fight counter.
        if normal and maximum and values[0] is None and not self.incomplete and self.first_hit and -.5<=self.first_hit-self.start<=7:
            if 0<=self.lost<maximum:
                values[0]=max(.001,1.-self.lost/maximum);estimates[0]=True
        board['boss_resources']=tuple(values)
        board['boss_estimates']=tuple(estimates)
        if board.get('boss_shield') is None:
            shield,on=self.shield(now,normal,maximum)
            if on:
                board['boss_shield']=shield
                board['shield_active']=True
                board['shield_estimate']=shield is not None
                board.setdefault('boss_scope',scope)
