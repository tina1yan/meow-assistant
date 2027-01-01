"""Independent, battle-scoped status channels for the public YYLOGS journals.

The meter already tails these files. Consume each new record once on the same
worker. Never infer a skill's cooldown from its buff duration, or from the
interval between two casts. An uncertain identity disables personal rows only.
"""
from collections import defaultdict
from math import isfinite
from yylogs.live_buff_monitor import _id, LiveBuffReader
from yylogs.tracking_profile import SISHI, ids_for, slot
from yylogs.tracking_feed import team_rows, choose_one, enrich, roster_of

# Only primary casts seen under these IDs. Do not count the subsequent hit,
# musical phrase or follow-up animation as a second use.
RECENT = {21001101:"鸾鹤舞翅", 21001105:"凌波滴露", 20303102:"不尽春生"}
RECENT_SECS = 24

def recent_entries(used_ms,now,watch):
    if not watch:return []
    timed={v['id'] for v in watch}
    return [dict(id=n,key=n,name=RECENT[n],cast=True,usedAt=stamp,
                 expires=stamp+RECENT_SECS*1000)
            for n,stamp in sorted(used_ms.items(),key=lambda p:-p[1])
            if n in RECENT and n not in timed and -.5<=(now-stamp)/1000<RECENT_SECS]

def number(v):
    return type(v) in (int,float) and isfinite(v)

def boss_actor(doc, snap, roster):
    boss = snap.get("bossActor")
    if not _id(boss):
        boss = None
    if boss in roster or boss and boss in (snap.get('actorNames') or {}):
        return None
    hp = (doc.get("bossHealth") or {}).get("rows") or []
    if not isinstance(hp,list) or len(hp)>256:
        return None
    actors = {row["actorHash"] for row in hp if isinstance(row,dict)
              and row.get("available") is True and _id(row.get("actorHash"))
              and row["actorHash"] not in roster}
    if boss:
        return boss if not actors or boss in actors else None
    return next(iter(actors)) if len(actors)==1 else None

def local_actor(doc, snap, roster, boss):
    actor = doc.get("localActor")
    from_status,status,_ = LiveBuffReader._resolve_own(snap)
    if status == "conflict" or actor and from_status and actor != from_status:
        return None
    me = actor or from_status
    return me if _id(me) and me in roster and me != boss else None

class JournalStatus:
    def __init__(self):
        self.scope = None
        self.profile = None
        self.watch = set()
        self.timed = {}
        self.rows = {}
        self.casts = {}
        self.me = self.boss = None
        self.roster = set()
        self.enabled = ()
        self.ready = False

    def clear(self):
        self.rows.clear()
        self.casts.clear()

    def bind(self, doc, snap, profile, enabled, session, start, now):
        """Keep the team and target independent from personal style/identity."""
        self.ready = False
        self.enabled = tuple(enabled)
        timer = doc.get("battleTimer") or {}
        scene = doc.get("encounterScene") or {}
        health = doc.get("health") or {}
        source = doc.get("source") or {}
        if (not enabled or not _id(session) or source.get("sessionId")!=session
                or source.get("mode")!="live" or timer.get("phase")!="active"
                or scene.get("present") is False or health.get("session")!="valid"
                or health.get("status") not in ("healthy","waiting") or health.get("stale")
                or health.get("gap") or not number(start) or not number(now) or now<start-.5):
            self.clear()
            return
        scope = (session, start, timer.get("key"), scene.get("spaceHash"))
        if scope!=self.scope:
            self.clear()
            self.scope=scope
        if self.profile!=profile:
            self.profile=profile
            self.watch={n for k in ("team","boss","own") for row in profile[k]
                        for n in ids_for(k,row["id"])}
            self.watch.add(SISHI)
            self.timed={r["id"]:r["seconds"] for r in profile["cd"] if r["id"]!=SISHI}
            self.clear()
        self.start,self.session,self.now = start,session,now
        self.roster = roster_of(doc)
        if (not isinstance(snap,dict) or not snap or (snap.get('source') or {}).get('sessionId')!=session):
            snap={}
        self.boss=boss_actor(doc,snap,self.roster)
        me=local_actor(doc,snap,self.roster,self.boss)
        if self.me!=me:
            self.casts.clear()
            self.me=me
        self.ready=True

    def allows(self,row,stamp):
        src=row.get("source")
        return (self.ready and isinstance(src,dict) and src.get("sessionId")==self.session
                and src.get("mode")=="live" and number(stamp)
                and self.start<=stamp<=self.now+.5 and not row.get("initial"))

    def cast(self,row,stamp):
        if (not self.me or row.get("sourceActorHash")!=self.me or
                row.get('actionKind')!='cast' or not self.allows(row,stamp)):
            return
        n=row.get('rawSkillId')
        if type(n)==str and len(n)<16 and n.isascii() and n.isdecimal():
            n=int(n)
        if type(n)==int and (n in self.timed or n in RECENT):
            self.casts[n]=max(stamp,self.casts.get(n,0))

    def effect(self,row,stamp):
        n=row.get('buffNo')
        if type(n)!=int or n not in self.watch or not self.allows(row,stamp):
            return
        target,instance=row.get('targetActorHash'),row.get('buffInstanceHash')
        if not _id(target) or not _id(instance):
            return
        key=target,n,instance
        prev=self.rows.get(key)
        if prev and stamp<prev[0]:
            return
        kind=row.get('kind')
        if kind=='remove_candidate':
            self.rows.pop(key,None)
            return
        if kind not in ('apply_candidate','update') or row.get("completeFields") is not True:
            return
        if len(self.rows)>=4096 and not prev:
            self.prune()
            if len(self.rows)>=4096:return
        seconds,origin=row.get("durationSeconds"),row.get('startTimestampSeconds')
        level=row.get("charge_level")
        stacks=level if type(level)==int and 1<=level<=999 else None
        if n in (200172,200173) and seconds==-1 and stacks:
            # This state has no timer. Remove on its explicit event, new pull
            # or a long interruption. Never invent a remaining duration.
            if not prev and kind!='apply_candidate':return
            self.rows[key]=(stamp,dict(id=n,expires=None,duration=None,stacks=stacks))
        elif number(seconds) and 0<seconds<=1800 and number(origin):
            until=origin+seconds
            if (origin < self.start-1 or origin>stamp+.55 or until<=self.now
                    or until<=stamp or until>self.now+seconds+.55):
                self.rows.pop(key,None)
                return
            if not prev and kind=='update' and 'start_ts' not in (row.get('changes') or {}):
                return
            self.rows[key]=(stamp,dict(id=n,expires=until*1000,duration=seconds,stacks=stacks))

    def prune(self):
        now=self.now*1000
        for key,(seen,row) in tuple(self.rows.items()):
            if (row['expires'] is not None and row['expires']<=now) or self.now-seen>1800:
                del self.rows[key]
        for k,stamp in tuple(self.casts.items()):
            if stamp+self.timed.get(k,RECENT_SECS)<=self.now:
                del self.casts[k]

    def merge(self,groups):
        if not self.ready:
            return groups
        self.prune()
        # All observed actors are resolved on every frame; a changing personal
        # identity never empties the other two strips.
        now=self.now*1000
        per_target=defaultdict(dict)
        for (actor,n,_),(_,row) in self.rows.items():
            if actor not in self.roster and actor!=self.boss:continue
            dest=per_target[actor]
            dest[n]=choose_one([dest[n],row]) if n in dest else row
        recipients=[]
        for actor in self.roster:
            for n,r in per_target.get(actor,{}).items():
                if r['expires'] is None:continue
                recipients.append(dict(actor=actor,buffNo=n,slot=slot(n),expiresAt=r['expires'],
                                       visibleUntil=r['expires'],durationSeconds=r['duration']))
        shared=team_rows({'buffs':recipients},self.profile,self.roster,now,self.me)
        result={}
        for panel in ('team','boss','own','cd'):
            active=result[panel]=[]
            if panel not in self.enabled:continue
            current={r.get("key",r["id"]):r for r in groups.get(panel,[])}
            target=self.boss if panel=="boss" else self.me
            if panel in ('own','cd') and not target:continue
            if panel=='boss' and not target:continue
            for watch in self.profile[panel]:
                n=watch["id"]
                if n in current:
                    active.append(current[n])
                    continue
                if panel=='team':value=shared.get(n)
                elif panel=='cd' and n!=SISHI:
                    ts=self.casts.get(n)
                    value=(dict(id=n,expires=(ts+self.timed[n])*1000,duration=self.timed[n],
                             estimated=True,cast=True) if ts else None)
                else:
                    actor_rows=per_target.get(target,{})
                    value=choose_one([actor_rows[i] for i in ids_for(panel,n) if i in actor_rows])
                if value:
                    active.append({**enrich(watch,value),"journal":True})
            if panel=='cd':
                recent=recent_entries({k:t*1000 for k,t in self.casts.items()},now,self.profile[panel])
                active.extend(dict(r,journal=True) for r in recent)
        return result
