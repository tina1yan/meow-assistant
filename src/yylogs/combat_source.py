"""Display the local combat log publisher's public JSON files. No game access."""
from __future__ import annotations
import json, math, os, re, time
from pathlib import Path
from dataclasses import dataclass,field
from yylogs.live_party_dps import LivePartyDps,_seconds
from yylogs.tracking_feed import StatusFeed
from yylogs.status_journal import JournalStatus
from yylogs.boss_mechanic_live import BossMechanicLive
from yylogs.dungeon_identity import resolve_dungeon_identity
from yylogs.move_in import stage_battle,regular
from yylogs.runtime_paths import default_workspace
from yylogs.manual_recording import atomic_json
from yylogs.meow_calls import Calls
from yylogs.encounter_vitals import MiaoVitals,Steady
from yylogs.collector_hub import choose_live, materialize_live
from yylogs.liquidzk_source import find_live
from yylogs.source_hub import fallback_status
from capture.live_log import line as live_line
from capture.supervise import matched_build
from capture.paths import engine_root

ISSUES=(ValueError,TypeError,KeyError,OSError,AttributeError,IndexError,RecursionError,OverflowError)
EMPTY='未找到 YYLOGS 数据目录  ·  正在自动查找，也可导入战报复盘'
WAITING='已找到 YYLOGS  ·  等待实时数据'
SOURCE_NAMES=('YYLOGS-Packet','战鉴','ZhanJian','YYLogs')

def read_map(file,limit=65536):
    if file.is_symlink() or file.is_junction() or not file.is_file() or file.stat().st_size>limit:return {}
    with file.open('rb') as f:
        buf=f.read(limit+1)
    if len(buf)>limit:return {}
    raw=json.loads(buf.decode('utf-8-sig'))
    return raw if isinstance(raw,dict) else {}

def local_dir(path):
    path=Path(path)
    return (path.is_absolute() and not str(path).startswith(('\\\\','//')) and not path.is_symlink()
            and not path.is_junction() and path.is_dir())

def paths():
    home=Path(os.environ['LOCALAPPDATA'])
    seen=set()
    owned=default_workspace()/'captures'/'logs_research'
    if local_dir(owned) and owned not in seen:
        yield owned
        seen.add(owned)
    for name in SOURCE_NAMES:
        root=home/name
        if not local_dir(root):continue
        try:cfg=read_map(root/'storage.json')
        except ISSUES:cfg={}
        choices=[root]
        if cfg.get('schema')=='yylogs.storage/1' and type(cfg.get('root'))==str:
            choices.insert(0,Path(cfg['root']))
        for folder in choices:
            if not local_dir(folder):continue
            origin=folder/'logs_research'
            if local_dir(origin) and origin not in seen:
                yield origin
                seen.add(origin)

def active(root,allowed=None):
    sessions=root/'manual_captures'
    if not local_dir(sessions):return
    loc=read_map(sessions/'active_session.json').get('folder')
    if not isinstance(loc,str) or not loc or loc.startswith(('\\\\','//')):return
    folder=Path(loc)
    if not folder.is_absolute():folder=sessions/folder
    allowed=allowed or (root,)
    if folder.parent.name!='manual_captures' or folder.parent.parent not in allowed:return
    sessions=folder.parent
    if not local_dir(sessions) or not local_dir(folder) or folder.resolve().parent!=sessions.resolve():return
    status=read_map(folder/'controller_status.json',1024*1024).get('state')
    if status not in ('recording','preparing'):return
    link=folder/'packet'
    if not local_dir(link):return
    service=read_map(link/'service.json')
    if service.get('message') not in ('采集已就绪','采集启动中'):return
    latest=service.get('latestPath')
    if type(latest)!=str or latest.startswith(('\\\\','//')):return
    latest=Path(latest)
    if not latest.is_absolute() or latest.name!='latest.json' or latest.parent.name!='capture':return
    if latest.parent.parent.parent!=link/'sessions':return
    if not regular(folder,latest.relative_to(folder),1024*1024):return
    return folder,latest

def mirror_state(state,session,start,now):
    # Mirror files do not necessarily carry a session ID. Always scope by
    # the verified capture directory and this pull's starting timestamp.
    if (state.get('source') or {}).get('sessionId') not in (None,session):return '等待镜位',False
    t=_seconds(state['updatedAt'])
    # The mirror file changes only on movement. A quiet interval in a
    # healthy pull does not invalidate the five fixed mirror positions.
    if t<start-.5 or t>now+.5:return '等待镜位',False
    def numeric(n):
        return type(n) in (int,float) and math.isfinite(n) and abs(n)<1e7
    def point(item):
        pos=item.get('pos')
        if isinstance(pos,list) and len(pos)>=2 and numeric(pos[0]) and numeric(pos[-1]):
            return pos[0],pos[-1]
    mirrors=state.get('mirrors') or []
    if len(mirrors)!=5:return '等待镜位',False
    coords={point(row) for row in mirrors}
    if None in coords or len(coords)!=5:return '等待镜位',False
    for row in mirrors:
        target=row.get('target_yaw')
        rotation=row.get('rotation_id')
        cancelled=rotation is not None and rotation==row.get('cancelled_rotation_id')
        yaw=target if row.get('rotating') and not cancelled and numeric(target) else row.get('yaw')
        if not numeric(yaw) and not (type(row.get('k')) is int and row['k'] in range(4)):
            return '等待朝向',False
    if not any(point(i) and i.get('actor') for i in (state.get('shops') or [])):return '镜位齐 · 等标记',False
    return '镜位就绪',True

def identity(snapshot):
    from yylogs.combat_rules import boss_name
    enc=(snapshot.get('encounterClock') or {}).get('identityContext') or snapshot.get('encounterIdentity') or {}
    scene=snapshot.get('encounterScene') or {}
    sid=enc.get('dungeonSid')
    if enc.get('spaceHash') and scene.get('spaceHash') and enc['spaceHash']!=scene['spaceHash']:return {},''
    if enc.get('spaceHash') and not scene.get('spaceHash'):
        # A counter-only session can identify a boss by its unique group.
        # Do not carry unverified room-specific NPCs into that decision.
        enc={}
    if isinstance(sid,str) and sid.isdecimal():sid=int(sid)
    group=snapshot.get('npcNo')
    data=resolve_dungeon_identity(sid,boss_group_id=group)
    label=boss_name(sid,group,enc.get('npcs') or []) or data.get('boss_name') or ''
    if label:data['boss_name']=label
    return data,label

@dataclass
class Reading:
    text:str=EMPTY
    connected:bool=False
    active:bool=False
    key:tuple=()
    link:tuple=()
    label:str=''
    boss:str=''
    board:dict=field(default_factory=dict)
    groups:dict=field(default_factory=dict)
    notes:tuple=()
    elapsed:float=0
    cue:str=''
    deadline:float=0
    settled:bool=False
    changed:int=0
    events:tuple=()
    stale:bool=False
    buff_status:str='等待状态'
    buff_ok:bool=False
    mirror_status:str='等待镜位'
    mirror_ok:bool=False

class Signals(BossMechanicLive):
    """Reuse the original event interpreter, scoped to the verified current battle."""
    def __init__(self):
        super().__init__()
        self.calls=Calls()
        self.observed=[]
        self.at=0
        self.start=0
        self.session=''
        self.next_scan=0
        self.vitals=MiaoVitals()
        self.steady=Steady()
        self._damage_off=0
        self.tracks=JournalStatus()
        self.track_files={}
    def _in_scope(self,row):
        source=row.get('source') or {}
        if source.get('sessionId') not in (None,self.session):return False
        stamp=self._parse_ts(row.get('observedAt'))
        return bool(stamp and self.start-.5<=stamp<=self.at+.65)
    def _on_action(self,row):
        if not self._in_scope(row):return
        if row.get('actionKind')=='cast' and not row.get('initial'):
            skill=str(row.get('rawSkillId',''))
            t=self._parse_ts(row.get('observedAt'))
            self.tracks.cast(row,t)
            if skill.isdecimal() and skill.startswith(('22800014','18500041')):
                self.observed.append((max(0.,t-self.start),skill))
                self.observed=self.observed[-256:]
            self.calls.action(row)
        if self.at-(self._parse_ts(row['observedAt']) or 0)<5:super()._on_action(row)
    def _on_encounter(self,row):
        if not self._in_scope(row):return
        self.vitals.encounter(row,self._parse_ts(row['observedAt']))
        self.calls.health(row)
        super()._on_encounter(row)
    def _on_buff(self,row):
        if not self._in_scope(row):return
        stamp=self._parse_ts(row['observedAt'])
        self.vitals.effect(row,stamp)
        self.tracks.effect(row,stamp)
        if self.calls.xu_start:self.calls.xu_effect(row,stamp)
        if self.at-stamp<5:super()._on_buff(row)
    def _on_damage(self,row):
        if self._in_scope(row):self.vitals.damage(row,self._parse_ts(row['observedAt']))
    def current(self,cap,start,session,now,members,doc=None,buff=None,channels=None):
        self.at,self.start,self.session=now,start,session
        if channels:
            self.tracks.bind(channels[0],buff,channels[1],channels[2],session,start,now)
        else:
            self.tracks.ready=False
        self.calls.names={m['id']:m['name'] for m in members}
        if now>=self.next_scan:
            self.next_scan=now+.45
            if not local_dir(cap/'battles'):return
            folder=self._find_battle_dir(cap)
            if folder!=self._battle_dir:
                self._reset_battle()
                self.tracks.clear()
                self.track_files.clear()
                self._damage_off=0
                self.vitals=MiaoVitals()
                self._battle_dir=folder
                self.calls.reset_calls()
                self.calls.names={m['id']:m['name'] for m in members}
                self.observed=[]
        folder=self._battle_dir
        if not folder or not local_dir(folder) or not local_dir(folder/'events'):return
        if not folder.resolve().is_relative_to(cap.resolve()):return
        # Drop timers when a public journal rotates or is truncated.
        for kind in ('buff','action'):
            base=folder/'events'/(kind+'-events.jsonl')
            journal=base if base.is_file() else Path(str(base)+'.ylz')
            marker=None
            if not journal.is_symlink() and journal.is_file():
                stat=journal.stat()
                marker=(journal.name,stat.st_dev,stat.st_ino)
            offset='_'+kind+'_off'
            if self.track_files.get(kind)!=marker or (marker and stat.st_size<getattr(self,offset)):
                (self.tracks.rows if kind=='buff' else self.tracks.casts).clear()
                setattr(self,offset,0)
            self.track_files[kind]=marker
        streams=[('encounter-events','encounter',self._on_encounter),('action-events','action',self._on_action),('buff-events','buff',self._on_buff)]
        if doc:
            old=self.vitals.actor
            self.vitals.bind(doc,buff,start)
            if self.vitals.actor:
                if old!=self.vitals.actor:self._buff_off=self._damage_off=self._encounter_off=0
                streams.append(('damage-events','damage',self._on_damage))
        for stem,kind,handler in streams:
            file=folder/'events'/(stem+'.jsonl')
            if file.is_symlink() or Path(str(file)+'.ylz').is_symlink():continue
            self._read_lines(file,handler,kind)
        self._flush_pending()
        self._expire_active()

class Publisher:
    """One background owner. UI never blocks waiting for incomplete JSON writes."""
    def __init__(self,workspace):
        self.workspace=Path(workspace)
        self.archive=self.workspace/'logs_research/yylogs_imported/battles'
        self.hold=None
        self.reader=LivePartyDps()
        self.states=None
        self.rules=None
        self.key=None
        self.current=None
        self.next_archive=0
        self.next_scan=0
        self.dirs=[]
        self.retry={}
        self.known_file=default_workspace()/'zhanjian-imports.json'
        try:self.known=set(read_map(self.known_file,2*1024*1024).get('ids',[]))
        except ISSUES:self.known=set()
        self.next_config=0
        self.logged_collector=''
        self.logged_combat=False
        self.logged_mechanic=False
    def ingest(self,now):
        if now<self.next_archive:return 0
        self.next_archive=now+3
        count=0;dirty=False
        for root in self.dirs:
            store=root/'yylogs_imported/battles'
            if not local_dir(store.parent) or not local_dir(store) or store.resolve()==self.archive.resolve():continue
            for folder in sorted(store.glob('battle_*'),reverse=True)[:4096]:
                uid=folder.name
                if uid in self.known or not re.fullmatch('battle_[0-9a-f]{24}',uid):continue
                if self.retry.get(uid,0)>now or not local_dir(folder):continue
                try:
                    if not regular(folder,'manifest.json',64000) or now-(folder/'manifest.json').stat().st_mtime<1:continue
                    if not (self.archive/uid).exists():
                        count+=int(stage_battle(folder,self.archive))
                    self.known.add(uid);dirty=True
                except ISSUES:
                    self.retry[uid]=now+15
                if count>=3:break
        if dirty:atomic_json(self.known_file,dict(ids=sorted(self.known)))
        return count
    def reset(self):
        self.key=self.current=self.states=self.rules=self.hold=None
        self.reader=LivePartyDps()
    def poll(self,profile,enabled,*,now=None,ingest=True,mechanics=True):
        now=time.time() if now is None else now
        if now>=self.next_config:
            self.dirs=list(paths());self.next_config=now+5
        message=Reading(WAITING if self.dirs else EMPTY)
        yylogs_pair=None
        for directory in self.dirs:
            try:
                pair=active(directory,self.dirs)
                if pair is None:continue
                message=self.fetch(*pair,profile,enabled,now,mechanics)
                if message.connected:
                    yylogs_pair=pair
                    break
            except ISSUES:
                message=Reading('正在等待 YYLOGS 完成本次写入',stale=True)
        liquid=None
        try:liquid=find_live(now=now)
        except ISSUES:liquid=None
        candidates=[]
        if message.connected and yylogs_pair:
            mirror=yylogs_pair[1].with_name('maoniang-mirror.json').is_file()
            candidates.append(dict(name='yylogs', live=True, supports=True, mirror=mirror, stamp=now, message=message))
        if liquid:
            candidates.append(dict(name='liquidzk', live=True, supports=True,
                                   mirror=liquid['mirror'], stamp=liquid['stamp'], liquid=liquid))
        choice=choose_live(candidates)
        if choice and choice['name']!=self.logged_collector:
            self.logged_collector=choice['name']
            live_line('collector selected %s', choice['name'])
            build=matched_build(engine_root())
            if build:
                live_line('client build matched %s', build)
        if choice and choice['name']=='liquidzk':
            try:
                capture=materialize_live(self.workspace, choice['liquid']['capture'], choice['liquid']['session'])
                origin=self.workspace/'logs_research'
                pair=active(origin,(origin,))
                if pair:
                    if self.current!=pair[1]:
                        self.reset();self.current=pair[1]
                    message=self.fetch(*pair,profile,enabled,now,mechanics)
                    if message.connected:
                        message.text=message.text.replace('YYLOGS','燕云 logs',1)
                        if not capture.joinpath('maoniang-mirror.json').is_file() and message.boss=='妙算':
                            message.mirror_status='燕云 logs 未写出镜面朝向'
                            message.mirror_ok=False
            except ISSUES:
                message=Reading('正在等待燕云 logs 完成本次写入',stale=True)
        elif choice and choice['name']=='yylogs':
            message=choice['message']
        if not message.connected:
            if self.hold and message.stale and 0<=now-self.hold[0]<.32:return self.hold[1]
            if self.current:self.reset()
            try:
                fallback=fallback_status(self.workspace, message.text, now=now)
                message=Reading(fallback['text'], connected=False, stale=message.stale)
            except ISSUES:
                pass
        elif message.active:self.hold=(now,message)
        if message.active and not self.logged_combat:
            self.logged_combat=True
            live_line('first combat event received')
        if (message.cue or message.events) and not self.logged_mechanic:
            self.logged_mechanic=True
            live_line('first mechanic event received')
        if ingest and not message.active:
            try:message.changed=self.ingest(now)
            except ISSUES:message.notes+=('战后同步暂不可用',)
        return message
    def fetch(self,folder,latest,profile,enabled,now,mechanics):
        if self.current!=latest:
            self.reset();self.current=latest
        board=self.reader.poll(folder,{'state':'recording'},now=now)
        doc=self.reader.current_snapshot
        if self.reader.latest!=latest or not doc:return Reading('YYLOGS 正在同步，请稍候',stale=True)
        health=doc.get('health') or {}
        src=doc.get('source') or {}
        session=src.get('sessionId')
        scene=doc.get('encounterScene') or {}
        timer=doc.get('battleTimer') or {}
        phase=timer.get('phase')
        end=phase=='finalized' and board.get('finished')
        if src.get('mode')!='live' or not isinstance(session,str) or not session or len(session)>160:
            return Reading('等待有效的 YYLOGS 会话')
        # A live publisher can heartbeat before the first counter or between
        # pulls. Never promote a heartbeat into an active fight or keep old HP.
        if (phase=='waiting' and health.get('session')=='valid' and not health.get('gap')
                and (health.get('status')=='waiting' or
                     (health.get('status')=='healthy' and health.get('stale') and
                      health.get('reason')=='Waiting for next server counter'))
                and not timer.get('startObservedAt')
                and not doc.get('counterProgress') and doc.get('publishedAt')
                and -1<=now-_seconds(doc['publishedAt'])<=4):
            self.key=self.hold=None
            return Reading('YYLOGS 已连接  ·  等待战斗数据',connected=True)
        t=_seconds(doc.get('lastPacketObservedAt') or doc.get('observedAt'))
        if end:t=_seconds(doc.get('observedAt'))
        if (health.get('gap') or health.get('stale') or health.get('session')!='valid' or
                health.get('status') not in ('healthy','waiting') or not -1<=now-t<=4):
            return Reading('YYLOGS 数据已中断  ·  等待新的实时统计')
        data,boss=identity(doc)
        label=data.get('label') or boss
        if label=='副本名称未解析':label=boss
        if scene.get('present') is False:label=boss=''
        roster=doc.get('actors') or []
        count=len(roster)
        waiting=(boss or label)+('  ·  %d 人'%count if 0<count<=100 else '')+'  ·  等待开战' if label else '等待入本'
        message=Reading('YYLOGS 已连接  ·  '+waiting,connected=True,label=label,boss=boss)
        lower=timer.get('startObservedAt') or (doc.get('encounterClock') or {}).get('startObservedAt')
        # Use the validated, current server counters even when joining a
        # fight after the start marker. No invented start, DPS or timer.
        untimed=bool(not lower and phase in ('unknown','waiting') and
                    self.reader.diagnostic_reason=='counter_without_timer' and
                    board.get('available') and board.get('members') and
                    (board.get('team_damage') or 0)>0 and doc.get('counterProgress') is True and
                    health.get('status')=='healthy' and not board.get('stale') and
                    -.2<=now-_seconds(doc.get('observedAt'))<4)
        if scene.get('present') is False or (not untimed and (not lower or (phase!='active' and not end))):
            self.key=None
            return message
        if untimed:
            return self.counter_only(message,latest,folder,doc,board,profile,enabled,session,now)
        start=_seconds(lower)
        if start>t+.5 or t-start>21600 or (timer.get('spaceHash') and timer['spaceHash']!=scene.get('spaceHash')):return message
        key=(str(latest),session,lower,scene.get('spaceHash'),boss)
        if key!=self.key:
            self.key=key;self.states=StatusFeed(profile);self.rules=Signals()
        if self.states.profile!=profile:self.states=StatusFeed(profile)
        data_key=board.get('key')
        if (data_key and tuple(data_key)!=(session,lower)) or board.get('stale'):
            board={k:v for k,v in board.items() if k.startswith('boss_')}
        board=dict(board, key=(session,lower),boss_name=boss,boss_shield=board.get('boss_shield'))
        board.setdefault('members',[])
        board.setdefault('duration',None)
        board.setdefault('message','等待队伍计数')
        board.setdefault('finished',False)
        message.active=True;message.settled=bool(end);message.key=key
        message.elapsed=max(0.,t-start)
        message.board=board
        message.link=(str(latest.parent),session) if boss=='妙算' and not end else ()
        verified_buff=None
        if not enabled:message.buff_status='浮窗已关'
        if not end and enabled:
            # The meter and status panels must use the same battle clock and
            # roster, even if latest.json changes while this poll is in flight.
            try:
                path,buff,_,reason=self.states.reader.read_snapshot(folder,'recording')
                if path==latest and buff and not reason:
                    groups,_,token=self.states.present(doc,buff,now*1000,enabled,latest,read_casts=False)
                    if token and token[:2]==(latest,session) and token[2]+1>=start*1000:
                        verified_buff=buff
                        message.groups=groups
                        message.buff_ok=True
                        message.buff_status=f"{sum(len(v) for v in groups.values())} 项"
                        # A live actor roster may be more complete than the
                        # independently published name table. Match by actor only.
                        names=buff.get('actorNames') or {}
                        updated=[]
                        for member in board['members']:
                            actor=member['id']
                            name=names.get(actor) if isinstance(names,dict) else None
                            if isinstance(name,str) and name.strip() and member.get('name_source') in ('self','unknown','martial'):
                                member=dict(member,name_source='nickname',reported_name=name.strip()[:160],name=name.strip()[:160]+(' · 本人' if actor==doc.get('localActor') else ''))
                            updated.append(member)
                        board['members']=updated
            except ISSUES:
                self.states.reset()
        if not end and (mechanics or message.link or enabled):
            try:
                self.rules.current(latest.parent,start,session,now,board['members'],doc if message.link else None,
                                   verified_buff,(doc,profile,enabled))
                if enabled:
                    message.groups=self.rules.tracks.merge(message.groups)
                    count=sum(len(v) for v in message.groups.values())
                    if count or message.buff_ok:
                        journal=any(r.get('journal') for seq in message.groups.values() for r in seq)
                        message.buff_status=f"{count} 项"+(" · 事件" if journal else "")
                        message.buff_ok=True
                if message.link:
                    self.rules.vitals.apply(board,doc,data.get('dungeon_sid'),now,key)
                live=self.rules._snapshot().get('active') or {}
                age=now-(self.rules._parse_ts(live.get('observedAt')) or 0)
                delivery = live.get('skill_id') in ('buff:2050094','buff:2050107') or '送货成功' in str(live.get('name') or '')
                if mechanics and -.7<=age<=4 and live.get('boss')==boss and not delivery:
                    message.cue=live.get('name','')[:26]
                message.events=tuple(self.rules.observed)
                c=self.rules.calls
                special=c.miao_hint(now) if boss=='妙算' else c.xu_hint(now) if boss=='虚妄身' else ''
                if mechanics:
                    message.notes=(special or (c.cue if now<c.until else ''),c.down if now<c.down_end else '')
                    message.deadline=c.due-now if c.due>now else 0
            except ISSUES:pass
        self.rules.steady.update(board,key,now)
        count=len(board['members'])
        message.text='YYLOGS · '+('已结算' if end else '实时')+'  ·  '+(label or '首领待识别')+f'  ·  {count} 人'
        if message.link:
            try:
                state=read_map(latest.with_name('maoniang-mirror.json'),1024*1024)
                message.mirror_status,message.mirror_ok=mirror_state(state,session,start,now)
            except ISSUES:pass
        return message

    def counter_only(self,message,latest,folder,doc,board,profile,enabled,session,now):
        # Counter mode deliberately has no encounter event reader. Do not
        # attach a previous pull's casts, shield, HP, target or turn orders.
        key=(str(latest),session,'counter',doc.get('npcNo'),message.boss)
        if self.key!=key or not self.states or self.states.profile!=profile:
            self.key=key
            self.states=StatusFeed(profile)
            self.rules=None
        message.active=True
        message.key=key
        message.board=dict(board, key=(session,'counter'), untimed=True, duration=None,
                           team_dps=None, boss_name=message.boss, boss_shield=None,
                           boss_resources=(None,None,None), finished=False)
        message.text='YYLOGS · 中途接入  ·  '+(message.boss or '实时伤害')+f"  ·  {len(board['members'])} 人  ·  开战时间未知"
        message.mirror_status='等待本轮镜位'
        if not enabled:
            message.buff_status='浮窗已关'
            return message
        try:
            path,buff,_,reason=self.states.reader.read_snapshot(folder,'recording')
            if path==latest and buff and not reason:
                groups,_,token=self.states.present(doc,buff,now*1000,enabled,latest)
                if token and token[:2]==(latest,session):
                    message.groups=groups
                    message.buff_ok=True
                    message.buff_status=f"{sum(len(v) for v in groups.values())} 项"
        except ISSUES:
            self.states.reset()
        return message
