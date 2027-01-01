"""Seal and import individual encounters while the manually started decoder runs."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import time
from uuid import uuid4

from yylogs.manual_recording import atomic_json, read_json
from yylogs.overlay_diagnostics import encode_packet_snapshot
from yylogs.packet_auto_save import PacketAutoSave
from yylogs.packet_limits import SESSION_SECONDS, MAX_BATTLE_MS
from yylogs.packet_records import MAX_LEDGER, import_packet_battle, snapshot_from_battle, timestamp
from yylogs.packet_round_choice import COMMAND, choice_json, round_key, round_preferences

LEDGERS = ('damage-events', 'buff-events', 'action-events', 'sync-events', 'encounter-events', 'timer-events', 'settlement-details', 'statistics')
SESSION_BYTES = 4 * 1024 * 1024 * 1024


def import_checkpoint(capture, token, rounds, store):
    """Only consume decoder-flushed prefixes; later/torn appends are invisible."""
    from yylogs.battle_records import _save_payload
    capture = Path(capture).resolve()
    file = capture/'checkpoints'/(token+'.json')
    if file.is_symlink() or file.is_junction() or not file.resolve().is_relative_to(capture):
        raise ValueError('本场保存路径无效')
    if file.stat().st_size > 68*1024*1024:raise ValueError('本场保存元数据过大')
    value = json.loads(file.read_text('utf8'))
    if (value.get('schema')!='yylogs.packet-checkpoint/1' or value.get('token')!=token
            or value.get('session')!=rounds[0]['session'] or value.get('error')):
        raise ValueError(value.get('error') or '本场保存证据不匹配')
    files = value.get('files')
    allowed = {name+suffix for name in LEDGERS for suffix in ('.jsonl','.jsonl.ylz')}
    if (not isinstance(files,dict) or set(files)-allowed or any(
            type(size) is not int or not 0<=size<=MAX_LEDGER for size in files.values())):
        raise ValueError('本场账本边界无效')
    battles = value.get('battles')
    if not isinstance(battles,list) or len(battles)!=len(rounds):raise ValueError('本场保存数量不匹配')
    names = value.get('identities',[])
    if not isinstance(names,list) or len(names)>5000 or any(not isinstance(row,dict) for row in names):
        raise ValueError('本场名称快照无效')
    saved = []
    for row,task in zip(battles,rounds):
        if row.get('id')!=task['battle'] or not isinstance(row.get('text'),str):raise ValueError('本场保存场次不匹配')
        path = task['path'].resolve()
        if path != capture/'battles'/task['battle']/'battle.json':raise ValueError('本场存档路径无效')
        battle_files = row.get('files') if row.get('storage') == 'battle' else files
        if (not isinstance(battle_files, dict) or set(battle_files)-allowed or any(
                type(size) is not int or not 0<=size<=MAX_LEDGER for size in battle_files.values())):
            raise ValueError('本场独立账本边界无效')
        from yylogs.packet_battle_logs import is_independent
        independent = is_independent(path)
        if independent != (row.get('storage') == 'battle'):
            raise ValueError('本场账本布局与封存证据不匹配')
        snapshot = snapshot_from_battle(path,battle_bytes=row['text'].encode('utf8'),ledger_limits=battle_files,identity_names=names)
        if (snapshot['session'],snapshot['battle_id'],snapshot['start'],snapshot['partial']) != (
                task['session'],task['battle'],task['start'],bool(task.get('partial',False))):raise ValueError('本场存档身份不匹配')
        canonical = path.with_name('saved-snapshot.json')
        if canonical.exists():
            from yylogs.packet_records import validate_snapshot
            if canonical.is_symlink() or canonical.stat().st_size>MAX_LEDGER:raise ValueError('已保存快照无效')
            raw = canonical.read_bytes()
            old = validate_snapshot(json.loads(raw))
            if (old['session'],old['battle_id'],old['start']) != (snapshot['session'],snapshot['battle_id'],snapshot['start']):
                raise ValueError('已保存快照场次冲突')
        else:
            raw = encode_packet_snapshot(snapshot, path)
            temporary = canonical.with_name('saved-snapshot.'+token+'.tmp')
            temporary.write_bytes(raw)
            temporary.replace(canonical)
        logs = {'path':path,'battle_bytes':row['text'].encode('utf8'),'identities':names,'limits':battle_files} if independent else None
        report = _save_payload({'packet_snapshot.json':raw},store,packet_logs=logs,index_only=True)
        from yylogs.capture_dependency import capture_archive_for_capture_path, link_record_to_capture
        archive = capture_archive_for_capture_path(capture)
        if archive is not None:
            link_record_to_capture(Path(store)/report['id'], archive)
        saved.append({**task,'record_id':report['id']})
    if battles and all(row.get('storage') == 'battle' for row in battles):
        file.unlink(missing_ok=True)
    return saved


class PacketRoundSaver:
    def __init__(self, folder, store, *, auto_save=None):
        self.root, self.store = Path(folder).resolve(), Path(store)
        self.watcher = PacketAutoSave(self.root)
        self.pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix='packet-round-save')
        self.request = self.future = None
        self.saved = []
        self.error = None
        self.retry_at = 0
        self.closed = False
        self.choice_enabled = auto_save is not None
        self.auto_save = auto_save is not False
        self.manual_used = not self.auto_save
        self.held = {}
        self.discarded = {}
        self.selected = {}
        self.last_command = None
        self.choice_notice = None
        self.offered = None

    @property
    def record_ids(self):return [row['record_id'] for row in self.saved if (self.store/row['record_id']).is_dir()]

    @property
    def saved_paths(self):return {row['path'].resolve() for row in self.saved}

    def _accept(self, saved):
        for row in saved:
            self.watcher.acknowledge(row['key'])
            if self.selected.pop(row['key'], None) is not None:
                self.choice_notice = row['key'], '本场已保存，采集继续'
            if row['path'].resolve() not in self.saved_paths:self.saved.append(row)
            from yylogs.capture_dependency import link_record_to_capture
            link_record_to_capture(self.store/row['record_id'], self.root)
        # This marker is published only after the validated battle bundles exist.
        atomic_json(self.root/'packet_records.json',{'record_ids':self.record_ids})
        atomic_json(self.root/'packet_rounds.json',{'schema':'yylogs.packet-rounds/1','rounds':[
            {'key':list(row['key']),'battle':row['battle'],'record_id':row['record_id'],
             'path':str(row['path'])} for row in self.saved]})
        self.error = None

    def _choices(self, status):
        if not self.choice_enabled:
            return None
        previous = self.auto_save
        preferences = round_preferences(self.root.parents[1])
        auto_save = preferences.get('auto_save')
        if type(auto_save) is bool:
            self.auto_save = auto_save
        self.manual_used |= not self.auto_save
        if not previous or not self.auto_save:
            # A later toggle must not release a backlog of previously held rounds.
            for row in status['rounds']:
                if not self.request or not any(r['key'] == row['key'] for r in self.request['rounds']):
                    self.held.setdefault(row['key'], row['path'])
        latest = status.get('latest_round_key')
        offered = next((row for row in status['rounds'] if row['key'] == latest
                        and latest in self.held and latest not in self.selected
                        and latest not in self.discarded
                        and (not self.request or not any(r['key'] == latest for r in self.request['rounds']))), None)
        previous_offer, self.offered = self.offered, offered
        try:
            command = choice_json(self.root / COMMAND, self.root)
        except (OSError, ValueError, TypeError):
            command = {}
        token = command.get('token')
        if (isinstance(token, str) and len(token) == 32 and token != self.last_command
                and all(c in '0123456789abcdef' for c in token)):
            self.last_command = token
            action = command.get('action')
            key = round_key(command.get('key'))
            target = offered if offered and key == offered['key'] else None
            submitted = command.get('requested_at_ms')
            if (target is None and action == 'save' and latest and previous_offer
                    and key == previous_offer['key'] and type(submitted) is int
                    and timestamp(key[2]) <= submitted < timestamp(latest[2])):
                # Save was submitted before the pull, but both reached this poll together.
                target = previous_offer
            if not target or command.get('battle') != target['battle'] or action not in ('save', 'discard'):
                self.choice_notice = latest, '本场已变更，未执行操作'
            else:
                if action == 'discard':
                    self._discard(key, target['path'], '本场已清除，等待下一场')
                else:
                    self.selected[key] = target['path']
                    self.choice_notice = key, '正在保存本场，采集继续'
                if target is offered:
                    self.offered = None
        if latest:
            for key, path in list(self.held.items()):
                if key != latest and key not in self.selected:
                    self._discard(key, path)
        return self.offered

    def _discard(self, key, path, notice=None):
        self.held.pop(key, None)
        self.discarded[key] = path
        self.watcher.acknowledge(key)
        self.watcher.skip_paths.add(path)
        if notice:
            self.choice_notice = key, notice

    @staticmethod
    def _choice(row):
        return {'key': list(row['key']), 'battle': row['battle']} if row else None

    def finish_choices(self):
        """After the child has stopped, include the last flushed battle and command."""
        status = self.watcher.poll(final=True)
        self._choices(status)
        latest = status.get('latest_round_key')
        # A Save command accepted just as the service stopped may not have
        # reached a checkpoint. Keep it available if final import fails.
        offered = next((row for row in status['rounds'] if row['key'] == latest and
                        latest in self.held and latest not in self.discarded and
                        row['path'].resolve() not in self.saved_paths), None)
        return {'latest_round_key':status.get('latest_round_key'),
                'deferred_round_choice':self._choice(offered),
                'saved_round_keys':[list(row['key']) for row in self.saved],
                'discarded_round_keys':[list(key) for key in list(self.discarded)[-32:]],
                'round_choice_ack':self.last_command}

    def poll(self, *, now=None):
        now = time.monotonic() if now is None else now
        try:
            if self.future and self.future.done():
                future,self.future = self.future,None
                self._accept(future.result())
                self.request = None
            if self.request and not self.future:
                request = self.request
                if (request['capture']/'checkpoints'/(request['token']+'.json')).is_file():
                    self.future = self.pool.submit(import_checkpoint,request['capture'],request['token'],request['rounds'],self.store)
                elif (request['capture']/'completion.json').is_file():
                    self.future = self.pool.submit(import_completed_rounds, request['rounds'], self.store)
                elif now-request['at']>12:
                    self.request = None
                    raise ValueError('采集端未响应本场保存；原始数据保留，稍后重试')
        except Exception as exc:
            self.error,self.retry_at = str(exc),now+5
            self.request = None
        status = self.watcher.poll(now=now)
        offered = self._choices(status)
        if offered and offered['key'] in self.discarded:
            offered = None
        ready = [row for row in status['rounds'] if row['ready'] and row['key'] not in self.discarded
                 and (row['key'] in self.selected or
                      (self.auto_save and row['key'] not in self.held))]
        if ready and self.request is None and self.future is None and now>=self.retry_at:
            capture = ready[0]['path'].parent.parent.parent
            rounds = [row for row in ready if row['path'].parent.parent.parent==capture][:32]
            token = uuid4().hex
            try:
                self.request = {'capture':capture,'rounds':rounds,'token':token,'at':now}
                if (capture/'completion.json').is_file() or (
                        self.watcher.current_capture is not None and self.watcher.current_capture != capture):
                    # This decoder is gone, but the old round is already on
                    # disk. The replacement connection need not serve it.
                    self.future = self.pool.submit(import_completed_rounds, rounds, self.store)
                else:
                    atomic_json(capture/'checkpoint-request.json',{'schema':'yylogs.packet-checkpoint-request/1',
                        'token':token,'battles':[row['battle'] for row in rounds]})
            except OSError as exc:
                self.request = None
                self.error,self.retry_at = str(exc),now+5
        return {'auto_save_pending':bool(ready or self.request or self.future or
                    any(row['key'] in self.selected or self.auto_save and row['key'] not in self.held
                        for row in status['rounds'])),
                'waiting_for_battle':status['waiting_for_battle'],
                'round_save_diagnostic':status.get('auto_save_diagnostic'),
                'record_ids':self.record_ids,'rounds_saved_verified':bool(self.saved),
                'saved_round_keys':[list(row['key']) for row in self.saved], 'round_save_error':self.error,
                **({'round_choice': self._choice(offered),
                    'latest_round_key':status.get('latest_round_key'),
                    'round_choice_ack':self.last_command,
                    'round_choice_notice':self.choice_notice[1] if self.choice_notice
                                       and self.choice_notice[0] == status.get('latest_round_key') else None,
                    'discarded_round_keys':[list(key) for key in list(self.discarded)[-32:]]}
                   if self.choice_enabled else {})}

    def stop_import_options(self, *, stopped_by_user):
        """Stop & Save may save the current round, not an older held/discarded round."""
        exclude = self.saved_paths
        if not self.manual_used:
            return {'exclude_battles': exclude}
        selected = {path.resolve() for path in self.selected.values()}
        if stopped_by_user:
            latest = self._latest_final_path()
            if latest is not None:
                selected.add(latest)
        discarded = {path.resolve() for path in self.discarded.values()}
        held = {path.resolve() for path in self.held.values()}
        return {'exclude_battles': exclude | discarded | (held - selected),
                'only_battles': None if self.auto_save else selected}

    def _latest_final_path(self):
        newest = self.watcher.newest
        path = None
        for index, candidate in enumerate((self.root / 'packet/sessions').glob('*/capture/battles/*/battle.json')):
            if index >= 4096:
                return None
            try:
                row = self.watcher._json(candidate, limit=4*1024*1024)
                clock = row.get('clock') or {}
                start = clock.get('startObservedAt')
                lower = timestamp(start)
                key = (str(candidate.parents[2] / 'latest.json'), (row.get('source') or {}).get('sessionId'), start)
                if (round_key(key) is None or row.get('id') != candidate.parent.name
                        or not 0 < timestamp(clock.get('endObservedAt')) - lower <= MAX_BATTLE_MS
                        or row.get('status') == 'active'):
                    continue
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            if newest is None or lower > newest[0] or (lower, key) == newest:
                newest, path = (lower, key), candidate
        return path.resolve() if path is not None else None

    def close(self):
        if self.closed:return
        self.closed = True
        try:
            if self.future:
                future,self.future = self.future,None
                self._accept(future.result())
            elif self.request:
                req = self.request
                if (req['capture']/'checkpoints'/(req['token']+'.json')).is_file():
                    self._accept(import_checkpoint(req['capture'],req['token'],req['rounds'],self.store))
        except Exception as exc:self.error = str(exc)
        finally:
            self.request = None
            self.pool.shutdown(wait=True)


def capture_bytes(folder):
    root = Path(folder).resolve()
    total = 0
    stack = [root]
    while stack:
        directory = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except FileNotFoundError:
            continue
        for entry in entries:
            path = Path(entry.path)
            try:
                if path.is_symlink() or path.is_junction():
                    raise ValueError('采集目录存在越界链接')
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                elif entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
            except FileNotFoundError:
                # 采集写入端会并发替换临时文件，扫描期间消失的条目直接跳过。
                continue
    return total


def import_completed_rounds(rounds, store):
    from yylogs.capture_dependency import capture_archive_for_capture_path, link_record_to_capture
    saved = []
    for row in rounds:
        record_id = import_packet_battle(
            row['path'], store, keep_unsealed_source=True,
            expected=(row['session'], row['battle'], row['start']))
        archive = capture_archive_for_capture_path(row['path'])
        if archive is not None:
            link_record_to_capture(Path(store)/record_id, archive)
        saved.append({**row, 'record_id': record_id})
    return saved
