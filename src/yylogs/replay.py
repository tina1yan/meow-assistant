"""Project saved events on a seekable clock. No source files are changed."""
from bisect import bisect_right
from pathlib import Path
import json
from collections import defaultdict
from datetime import datetime
from time import time
from yylogs.damage_kinds import event_kind
from yylogs.packet_records import timestamp
from yylogs.packet_observations import buff_tracks
from yylogs.meow_calls import Calls,CASTS
from yylogs.tracking_profile import ids_for, PANELS, SISHI
from yylogs.status_journal import RECENT,recent_entries

MIRROR_SKILLS={'2280001407','2280001408','2280001409','2280001411','2280001412','2280001423'}
MIRROR_BUFFS={'2050068','2050094','2050107','2050108','2050201'}

def clock(seconds):
    return f'{int(seconds)//60:02}:{int(seconds)%60:02}'

def index(series):
    pairs=sorted(series,key=lambda row:row[0])
    return [i[0] for i in pairs],[i[1] for i in pairs]

def last(series,t):
    if not series:return None
    keys,rows=series
    n=bisect_right(keys,t)
    return rows[n-1] if n else None

def meter(rows,duration,key,message,boss='',**extra):
    visible=sorted(rows,key=lambda m:-(m['dps'] or m['damage'] or 0))
    total=sum(m['damage'] for m in rows)
    return dict(key=key,members=visible,duration=duration,finished=True,
                team_damage=total,team_dps=total/duration if duration else None,
                message=message,boss_name=boss,**extra)

def display_member(m):
    name=m.get('name') or '未命名'
    if m.get('local') and not name.startswith('我 · '):name='我 · '+name
    return {**m,'name':name}

class Replay:
    def __init__(self,report):
        src=report.get('buff_timeline',{}).get('packet_snapshot')
        if not src:raise ValueError('此战报只包含汇总，无法回放逐事件浮窗')
        self.rid=report['id']
        self.encounter=report['encounter_label']
        self.boss=report.get('boss_name') or self.encounter
        self.dungeon=report.get('dungeon_sid')
        self.seconds=float(report['duration'])
        self.origin=origin=timestamp(src['start'])
        self.length=(timestamp(src['end'])-origin)/1000
        self.members={m['id']:m for m in report['members']}
        self.own=next((m['id'] for m in self.members.values() if m.get('local')),None)
        self.boss_ids=set(src.get('boss_ids',[]))
        self.resources={}
        for group,field in [('hp','hp'),('qi','qi'),('virtual_hp','hp')]:
            points=[]
            for r in src.get(group,[]):
                num,denom=r.get(field),r.get(field+'_max')
                if group=='virtual_hp':num,denom=r.get('virtual_hp',num),r.get('hp_max',denom)
                ratio=None
                if not r.get('gap') and num is not None and denom and 0<=num<=denom:
                    ratio=(num/denom,(num,denom))
                points.append((timestamp(r['timestamp'])-origin,ratio))
            self.resources[group]=index(points)
        hits=defaultdict(list)
        for row in src.get('hits',[]):
            who=row['source']
            if who in self.members and event_kind({'calcpoint_id':row.get('calcpoint')})[0]=='damage':
                hits[who].append((timestamp(row['time'])-origin,row['amount']))
        self.amounts={}
        for who,entries in hits.items():
            samples=[];total=0
            for when,amount in sorted(entries):
                total+=amount
                samples.append((when,total))
            self.amounts[who]=index(samples)
        self.tracks=defaultdict(list)
        for track in buff_tracks(src,include_members=True,apply_names=False):
            target=track['target_entity_id']
            if target not in self.members and target not in self.boss_ids:continue
            for row in track['segments']:
                begin,end=row['start_ms'],row['end_ms']
                if end<=begin:continue
                stacks=(row.get('fields') or {}).get('charge_level') or (row.get('fields') or {}).get('level') or 1
                if type(stacks) not in (int,float):stacks=1
                self.tracks[track['buff_no']].append((begin,end,target,stacks,row['right_censored']))
        self.cast=defaultdict(list)
        messages=[]
        events=[]
        mirror=[]
        health=[]
        for buff in src.get('buffs',[]):
            if str(buff.get('buffNo')) not in MIRROR_BUFFS or buff.get('kind') not in ('snapshot','update','apply_candidate','remove','remove_candidate'):continue
            stamp=timestamp(buff['observedAt'])
            if origin-500<=stamp<=origin+self.length*1000:
                mirror.append(dict(observedAt=int(stamp),buffNo=str(buff['buffNo']),kind=buff['kind']))
        # The summary can contain only player casts. Restore boss casts from
        # the saved, hash-checked event list when the sidecar is available.
        seen=set()
        logs=Path(report.get('record_folder') or '.')/'packet_logs'
        if report.get('record_folder') and logs.is_dir() and not logs.is_symlink() and not logs.is_junction():
            from yylogs.packet_records import _verified_bundle_ledger
            info={}
            try:
                info=json.loads((logs/'manifest.json').read_text('utf8'))
                for act in _verified_bundle_ledger(logs,info['files'],'action-events'):
                    skill=str(act.get('rawSkillId'))
                    if act.get('actionKind')!='cast' or act.get('initial') or skill not in (*CASTS,*MIRROR_SKILLS,'2280001425'):continue
                    when=timestamp(act['observedAt'])-origin
                    if 0<=when<=self.length*1000 and (skill,when) not in seen:
                        if skill in (*CASTS,'2280001425'):events.append((when,'skill',act))
                        if skill in MIRROR_SKILLS:mirror.append(dict(observedAt=int(when+origin),rawSkillId=skill))
                        seen.add((skill,when))
            except (KeyError,ValueError,OSError,TypeError):pass
            try:
                for e in _verified_bundle_ledger(logs,info['files'],'encounter-events'):
                    if e.get('kind')!='member-health' or not e.get('available') or e.get('actorHash') not in self.members:continue
                    ms=timestamp(e['observedAt'])-origin
                    if 0<=ms<=self.length*1000 and type(e.get('currentHp')) in (int,float):
                        health.append((ms,'hp',dict(actor=e['actorHash'],hp=e['currentHp'],timestamp=e['observedAt'])))
            except (KeyError,ValueError,OSError,TypeError):health.clear()
        for act in src.get('actions',[]):
            if act.get('actionKind')!='cast' or act.get('initial'):continue
            when=timestamp(act['observedAt'])-origin
            if when<0:continue
            skill=act.get('rawSkillId')
            if self.own and act.get('sourceActorHash')==self.own and str(skill).isdigit():self.cast[int(skill)].append(when)
            if str(skill) in (*CASTS,'2280001425') and (str(skill),when) not in seen:events.append((when,'skill',act))
            if str(skill) in MIRROR_SKILLS and (str(skill),when) not in seen:mirror.append(dict(observedAt=int(when+origin),rawSkillId=str(skill)))
        self.mirrors=sorted(mirror,key=lambda row:row['observedAt'])[:2048]
        for times in self.cast.values():times.sort()
        events.extend(health)
        for row in (() if health else src.get('member_hp',[])):
            if row.get('actor') not in self.members or row.get('gap'):continue
            events.append((timestamp(row['timestamp'])-origin,'hp',row))
        calls=Calls();calls.names={key:m.get('name') for key,m in self.members.items()}
        self.markers=[]
        for when,kind,r in sorted(events,key=lambda e:e[0]):
            if kind=='skill':
                calls.action(r)
                if calls.cue:self.markers.append((when/1000,calls.cue))
            else:
                down=calls.down_end
                calls.health({'kind':'member-health','available':True,'actorHash':r['actor'],'currentHp':r.get('hp'),'observedAt':r['timestamp']})
                if down==calls.down_end:continue
                self.markers.append((when/1000,calls.down))
            messages.append((when,(calls.cue,calls.until,calls.due,calls.down,calls.down_end)))
        self.messages=index(messages)
        self.calls=Calls()

    def current(self,seconds,profile,filters):
        at=int(1000*min(self.length,max(0,seconds)))
        now=time()*1000
        groups={k:[] for k in PANELS}
        for panel in PANELS:
            for rule in profile[panel]:
                key=rule['id']
                if panel=='cd' and key!=SISHI:
                    times=self.cast.get(key,())
                    pos=bisect_right(times,at)
                    if pos:
                        left=times[pos-1]+1000*rule['seconds']-at
                        if left>0:groups[panel].append(dict(rule,duration=rule['seconds'],expires=now+left,estimated=True,key=key))
                    continue
                relevant={}
                for num in ids_for(panel,key):
                    for start,stop,target,stacks,censored in self.tracks.get(num,()):
                        if not start<=at<stop:continue
                        if panel=='boss' and target not in self.boss_ids:continue
                        if panel=='team' and target not in self.members:continue
                        if panel in ('own','cd') and (not self.own or target!=self.own):continue
                        if target in relevant and relevant[target][0]>start:continue
                        relevant[target]=(start,stop,stacks,censored)
                if not relevant:continue
                begin,end,stacks,censored=min(relevant.values(),key=lambda r:r[1])
                row=dict(rule,key=key,duration=(end-begin)/1000,expires=None if censored else now+end-at,stacks=stacks)
                if panel=='team':row.update(count=len(relevant),total=len(self.members),self_in=self.own in relevant)
                groups[panel].append(row)
        if self.own and at<int(self.length*1000):
            recent={}
            for n in RECENT:
                casts=self.cast.get(n,())
                pos=bisect_right(casts,at)
                if pos:recent[n]=now-(at-casts[pos-1])
            groups['cd'].extend(recent_entries(recent,now,profile['cd']))
        msg=last(self.messages,at)
        hint=''
        if msg:
            self.calls.cue,self.calls.until,self.calls.due,self.calls.down,self.calls.down_end=msg
            hint=self.calls.show((self.origin+at)/1000,*filters)
        resources=[last(self.resources[key],at) for key in ('hp','virtual_hp','qi')]
        hp=dict(boss_resources=tuple(row[0] if row else None for row in resources),boss_hp_numbers=tuple(row[1] if row else None for row in resources[:2]))
        final=at>=int(self.length*1000)
        members=[]
        for who,player in self.members.items():
            if final:
                row=display_member(player)
            else:
                damage=last(self.amounts.get(who),at) or 0
                if not damage:continue
                row=display_member(dict(id=who,name=player['name'],local=player.get('local'),style=player.get('style'),damage=damage,dps=damage*1000/at if at>0 else None))
            members.append(row)
        dps=meter(members,self.seconds if final else at/1000,self.rid,'回放 · 结算' if final else '回放 · 事件累计',self.boss)
        return dps,hp,groups,hint
