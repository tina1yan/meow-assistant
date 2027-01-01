"""Observe only the active, user-started capture's public battle archives."""
import json
import math
from pathlib import Path
import time
from yylogs.packet_limits import MAX_BATTLE_SECONDS, MAX_BATTLE_MS

from yylogs.packet_records import completion_signal, timestamp, _confirmed_reopen
from yylogs.packet_battle_logs import is_sealed_capture_interruption


class PacketAutoSave:
    def __init__(self, folder, *, maximum_wait=20.0, final_grace=1.5):
        self.root = Path(folder).resolve()
        self.maximum_wait, self.final_grace = maximum_wait, final_grace
        self.cache = {}
        self.pending = None
        self.ended_at = self.final_at = None
        self.encounters = {}
        self.completed = set()
        self.captures = set()
        self.latest_paths = {}
        self.current_capture = None
        self.capture_sessions = {}
        self.newest = None
        self.skip_paths = set()

    def acknowledge(self, key):
        self.completed.add(tuple(key))
        self.encounters.pop(tuple(key), None)

    def _observe_round(self, lower, key):
        if self.newest is None or lower > self.newest[0]:
            self.newest = lower, key

    def _json(self, path, *, limit=1024*1024):
        if path.is_symlink() or path.is_junction() or not path.resolve().is_relative_to(self.root):
            raise ValueError('Public battle path escaped the selected capture')
        stat = path.stat()
        if stat.st_size > limit:raise ValueError('Public battle file too large')
        signature = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
        old = self.cache.get(path)
        if old and old[0] == signature:return old[1]
        with path.open('rb') as stream:raw = stream.read(limit+1)
        if len(raw)>limit:raise ValueError('Public battle file too large')
        value = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(value,dict):raise ValueError('Public battle must be an object')
        if len(self.cache)>128:self.cache.clear()
        self.cache[path] = (signature,value)
        return value

    def poll(self, *, now=None, final=False):
        now = time.monotonic() if now is None else now
        empty = {'pending':False, 'ready':False, 'rounds':[], 'waiting_for_battle':False,
                 'auto_save_diagnostic':None}
        diagnostic = None
        try:
            service = self._json(self.root/'packet/service.json')
        except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
            service = {}
            diagnostic = f'采集状态暂不可读：{type(exc).__name__}'
        try:
            latest_value = service.get('latestPath')
            latest = Path(latest_value) if isinstance(latest_value,str) and latest_value else None
            sessions = self.root/'packet/sessions'
            if latest is not None:
                if (not latest.is_absolute() or latest.name!='latest.json' or latest.parent.name!='capture'
                        or not latest.is_relative_to(sessions) or not latest.resolve().is_relative_to(sessions)):
                    raise ValueError('Invalid selected session path')
                self.latest_paths[latest.parent] = latest
                self.captures.add(latest.parent)
                self.current_capture = latest.parent
            if final:
                # The last decoder may have changed between two status reads.
                for index, capture in enumerate(sessions.glob('*/capture')):
                    if index >= 128:break
                    if capture.resolve() != capture or capture.is_symlink() or capture.is_junction():continue
                    self.latest_paths.setdefault(capture, capture/'latest.json')
                    self.captures.add(capture)
            snapshots = {}
            for capture in sorted(self.captures):
                path = self.latest_paths.get(capture)
                if path is None:continue
                try:
                    pull = self._json(capture/'latest-pull.json', limit=4096)
                    session = (pull.get('source') or {}).get('sessionId')
                    start = pull.get('startObservedAt')
                    if isinstance(session, str) and session and isinstance(start, str):
                        self._observe_round(timestamp(start), (str(path), session, start))
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
                try:
                    snapshot = self._json(path)
                    session = (snapshot.get('source') or {}).get('sessionId')
                    if isinstance(session,str) and session:
                        self.capture_sessions[capture] = session
                        snapshots[capture] = snapshot
                        start = (snapshot.get('encounterClock') or {}).get('startObservedAt')
                        if start:
                            self._observe_round(timestamp(start), (str(path), session, start))
                    else:
                        diagnostic = diagnostic or '最新快照暂未包含有效会话，正在重试'
                except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
                    diagnostic = diagnostic or f'最新快照暂不可读：{type(exc).__name__}'
            candidates = []
            # Keep scanning known captures while service validation or latest.json is transient.
            for capture in sorted(self.captures):
                session = self.capture_sessions.get(capture)
                read_count = 0
                for index,path in enumerate((capture/'battles').glob('*/battle.json')):
                    if index >= 4096:
                        diagnostic = diagnostic or '战斗归档数量超过本轮扫描上限'
                        break
                    if path in self.skip_paths:
                        continue
                    if read_count >= 256:
                        diagnostic = diagnostic or '战斗归档数量超过本轮扫描上限'
                        break
                    read_count += 1
                    try:
                        battle = self._json(path)
                    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
                        diagnostic = diagnostic or f'单场战斗归档暂不可读：{type(exc).__name__}'
                        continue
                    clock = battle.get('clock') or {}
                    battle_session = (battle.get('source') or {}).get('sessionId')
                    if not isinstance(battle_session,str) or not battle_session:continue
                    if session and battle_session != session:continue
                    if path.parent.name!=battle.get('id'):continue
                    lower = timestamp(clock.get('startObservedAt'))
                    candidates.append((lower,path,battle,battle_session))
            snapshot = snapshots.get(latest.parent) if latest is not None else None
            live = (snapshot or {}).get('encounterClock') or {}
            timer = (snapshot or {}).get('battleTimer') or {}
            waiting = not live.get('startObservedAt') or bool(live.get('endObservedAt')) or (
                timer.get('startObservedAt')==live.get('startObservedAt') and timer.get('phase') in ('ended','finalized'))
            rounds = []
            for lower,path,battle,battle_session in sorted(candidates,key=lambda item:item[0]):
                clock,stats = battle['clock'],battle.get('statistics') or {}
                capture = path.parent.parent.parent
                key = (str(self.latest_paths.get(capture, capture/'latest.json')),battle_session,clock['startObservedAt'])
                self._observe_round(lower, key)
                if key in self.completed:continue
                timer = stats.get('battleTimer') or {}
                end = clock.get('endObservedAt')
                reason = clock.get('endReason')
                decoder_interrupted = False
                if reason == 'capture-stopped':
                    try:
                        decoder_interrupted = is_sealed_capture_interruption(
                            battle, self._json(capture/'completion.json', limit=4096))
                    except (OSError, ValueError):
                        pass
                partial = decoder_interrupted or (battle.get('status') == 'interrupted'
                           and timer.get('phase') == 'interrupted'
                           and reason != 'capture-stopped')
                complete = (battle.get('status') == 'ended'
                            and reason in ('server-battle-state','server-dungeon-finish','server-duration','server-counter-summary'))
                if (not (complete or partial) or not end or not 0<timestamp(end)-lower<=MAX_BATTLE_MS
                        or (stats.get('source') or {}).get('sessionId')!=battle_session):
                    self.encounters.pop(key,None)
                    continue
                entry = self.encounters.setdefault(key,{'ended_at':now,'final_at':None})
                duration = timer.get('durationSeconds')
                settled = (timer.get('phase')=='finalized' and timer.get('startObservedAt')==clock['startObservedAt']
                         and type(duration) in (int,float) and math.isfinite(duration) and 0<duration<=MAX_BATTLE_SECONDS
                         and timer.get('endObservedAt')==end)
                if reason == 'server-counter-summary' and (not settled or timer.get('counterSequenceValid') is not True):
                    continue
                if reason == 'server-counter-scene-exit' and (
                        not partial or timer.get('counterSequenceValid') is not True):
                    continue
                if settled and not partial and entry['final_at'] is None:entry['final_at']=now
                if not settled:entry['final_at']=None
                # The timer may finish before the scene's finish/reset message.
                # The decoder uses the same bounded window for replacement proof.
                reopened = _confirmed_reopen(clock)
                evidence_pending = (clock.get('outcomeEvidenceVersion') == 1
                                    and reason in ('server-duration', 'server-battle-state')
                                    and not reopened)
                grace = max(self.final_grace, min(18.5, self.maximum_wait)) if evidence_pending else self.final_grace
                # The decoder can rule out a replacement before the timeout.
                # Counter-only exits already have a fixed end and no reopen candidate.
                exit_ready = (partial and timer.get('startObservedAt') == clock['startObservedAt']
                              and timer.get('endObservedAt') == end
                              and (reason == 'server-counter-scene-exit'
                                   or clock.get('sceneExitReady') is True
                                   and completion_signal(clock) == 'scene_exit'))
                # A verified replacement has already closed the old scene's
                # archive to late counters. Keep the last same-pull snapshot.
                ready = (final or reopened or decoder_interrupted
                         or exit_ready and now-entry['ended_at']>=self.final_grace
                         or not partial and entry['final_at'] is not None and now-entry['final_at']>=grace
                         or now-entry['ended_at']>=self.maximum_wait)
                rounds.append({'key':key,'path':path,'session':battle_session,'start':clock['startObservedAt'],
                               'battle':battle['id'],'ready':ready,'wait_seconds':now-entry['ended_at'],
                               'settlement_finalized':settled,'partial':partial})
            selected = next((row for row in rounds if row['ready']),rounds[0] if rounds else {})
            return {**empty,**{k:v for k,v in selected.items() if k not in ('key','path')},
                    'pending':bool(rounds),'rounds':rounds,'waiting_for_battle':waiting,
                    'latest_round_key':self.newest[1] if self.newest else None,
                    'auto_save_diagnostic':diagnostic}
        except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
            # Missing/partial state is never evidence that battle ended.
            return {**empty,'latest_round_key':self.newest[1] if self.newest else None,
                    'auto_save_diagnostic':f'自动保存扫描暂不可用：{type(exc).__name__}'}
