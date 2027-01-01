"""Bounded display evidence from an already running packet session, not game access."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from stat import IO_REPARSE_TAG_MOUNT_POINT, S_ISLNK
import time

from yylogs.packet_limits import MAX_BATTLE_MS
from yylogs.observation_preferences import OWN_NAME_CONFLICT, OWN_NAME_WAITING

SCHEMA = 'yylogs.overlay-diagnostics/1'
JOURNAL = 'overlay-state.jsonl'
MAX_SAMPLES = 512
MAX_BYTES = 512 * 1024
MAX_LINE = 8192
MAX_IDS = 64
MAX_BUFF_ID = (1 << 53) - 1
HEARTBEAT_MS = 10000

WINDOW_STATES = ('visible', 'hidden', 'minimized', 'not_created')
DPS_LABELS = ('等待战斗数据', '等待队员伤害数据', '实时 DPS', '实时 DPS · 估算计时', '数据暂停', '本场结束',
              '本场已保存，等待下一场战斗', '本场数据暂存中，等待战斗状态', '连接恢复中，暂存上一场数据',
              '已离场，未收到结算', '已保存部分记录，未收到结算', '已收到计数，等待识别开战',
              '实时伤害 · 开战时间未确认', '采集中断，保留已采数据', '已开战 · 计时中，等待伤害统计')
SERVICE_STATES = {
    '采集已就绪': 'ready', '采集启动中': 'starting',
    '正在校验会话': 'validating', '正在校验游戏连接': 'validating',
    '正在初始化 KCP 游戏连接': 'validating', '正在恢复采集': 'recovering',
    '等待采集恢复': 'recovering', '无法采集': 'unsupported',
}
SERVICE_CODES = frozenset(SERVICE_STATES.values()) | {'unknown'}
BUFF_LABELS = ('未采集', '正在停止采集', '等待采集就绪', '等待采集恢复', '等待 Buff 数据',
               'Buff 数据暂不可用', OWN_NAME_CONFLICT, OWN_NAME_WAITING, '暂无生效 Buff',
               '等待 Boss 数据', '等待识别 Boss', 'Boss 数据暂不可用', '暂无生效 Debuff',
               '暂无生效效果', '未选择 Buff', '未选择 Debuff', '实时观测', '实时观测 · 仅本人', '实时观测 · Boss')
BUFF_IDS = ('watch_self', 'watch_boss', 'seen_any', 'seen_self', 'seen_boss', 'shown_self', 'shown_boss')
BUFF_FIELDS = {'window', 'label', 'snapshot', 'before_pull', 'own_identity', 'boss_target',
               'selection_pending', *BUFF_IDS}


def buff_ids(values):
    return sorted({no for no in values if type(no) is int and 0 < no <= MAX_BUFF_ID})[:MAX_IDS]


def window_state(widget):
    return 'hidden' if not widget.isVisible() else 'minimized' if widget.isMinimized() else 'visible'


def buff_state(window='not_created', label=None, selection=None, *, evidence=None,
               shown_self=(), shown_boss=(), selection_pending=False, before_pull=None):
    """Serialize only known labels, selection IDs and bounded display decisions."""
    from yylogs.live_buff_monitor import BUFF_SLOTS
    evidence = evidence or {}
    watches = (no for slot in selection.presets for no in BUFF_SLOTS[slot][1]) if selection else ()
    return {'window': window, 'label': label if label in BUFF_LABELS else None,
            'snapshot': evidence.get('snapshot', 'not_polled'),
            'before_pull': before_pull,
            'own_identity': evidence.get('own_identity', 'unknown'),
            'boss_target': evidence.get('boss_target', 'unknown'),
            'selection_pending': bool(selection_pending),
            'watch_self': buff_ids([*watches, *(selection.custom_ids if selection else ())]),
            'watch_boss': buff_ids(selection.boss_watch_ids if selection else ()),
            **{field: buff_ids(evidence.get(field, ())) for field in ('seen_any', 'seen_self', 'seen_boss')},
            'shown_self': buff_ids(shown_self), 'shown_boss': buff_ids(shown_boss)}


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode('utf8')


def _sample_ok(row, previous, end):
    if (not isinstance(row, dict) or set(row) != {'at_ms', 'capture', 'service', 'dps', 'buff'}
            or type(row['at_ms']) is not int or not previous < row['at_ms'] < end
            or row['capture'] not in ('preparing', 'recording')
            or not isinstance(row['service'], str) or row['service'] not in SERVICE_CODES):
        return False
    dps, buff = row['dps'], row['buff']
    return (isinstance(dps, dict) and set(dps) == {'window', 'label', 'rows', 'counters', 'clock', 'reason'}
            and dps['window'] in WINDOW_STATES[:3] and dps['label'] in (*DPS_LABELS, None)
            and type(dps['rows']) is int and 0 <= dps['rows'] <= 500
            and dps['counters'] in ('this_battle', 'other_or_held', 'none')
            and dps['clock'] in ('matching', 'missing', 'different')
            and dps['reason'] in ('unavailable', 'scene_changed', 'scene_absent', 'clock_missing',
                                  'clock_mismatch', 'invalid_counters', 'no_party', 'data', 'saved', 'counter_timer',
                                  'pull_clock')
            and isinstance(buff, dict) and set(buff) == BUFF_FIELDS
            and buff['window'] in WINDOW_STATES and buff['label'] in (*BUFF_LABELS, None)
            and buff['snapshot'] in ('not_polled', 'not_ready', 'recovering', 'missing',
                                     'invalid', 'stale', 'waiting', 'fresh', 'different_session')
            and (buff['before_pull'] is None or type(buff['before_pull']) is bool)
            and buff['own_identity'] in ('unknown', 'missing', 'conflict', 'manual', 'automatic')
            and buff['boss_target'] in ('unknown', 'not_watched', 'missing', 'identified')
            and type(buff['selection_pending']) is bool
            and all(isinstance(buff[key], list) and len(buff[key]) <= MAX_IDS
                    and all(type(no) is int and 0 < no <= MAX_BUFF_ID for no in buff[key])
                    and buff[key] == sorted(set(buff[key])) for key in BUFF_IDS))


def validate_overlay_diagnostics(value, end_ms):
    if (not isinstance(value, dict) or set(value) != {'schema', 'samples', 'limit_reached'}
            or value['schema'] != SCHEMA or type(value['limit_reached']) is not bool
            or not isinstance(value['samples'], list) or not 0 < len(value['samples']) <= MAX_SAMPLES):
        raise ValueError('悬浮窗诊断格式无效')
    previous = -1
    for row in value['samples']:
        if not _sample_ok(row, previous, end_ms):
            raise ValueError('悬浮窗诊断采样无效')
        previous = row['at_ms']
    if len(_encode(value)) > MAX_BYTES:
        raise ValueError('悬浮窗诊断超过大小限制')
    return value


def _battle_id(session, start):
    # Same identity as the decoder's BattleArchive, never a UI/DPS fallback key.
    return hashlib.sha256(f'{session}:{start}'.encode('utf8')).hexdigest()[:20]


def _unlinked(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True  # A new journal is opened with exclusive creation.
    return not S_ISLNK(info.st_mode) and getattr(info, 'st_reparse_tag', 0) != IO_REPARSE_TAG_MOUNT_POINT


def _read_journal(path, header):
    if not _unlinked(path) or not path.is_file():
        raise ValueError('无效的悬浮窗诊断路径')
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    size = len(raw)
    if size > MAX_BYTES:
        raise ValueError('悬浮窗诊断文件过大')
    # A checkpoint can run during an append. Ignore only an unfinished tail.
    *lines, tail = raw.split(b'\n')
    if (not lines or len(lines) > MAX_SAMPLES + 1 or any(len(line) >= MAX_LINE for line in lines)
            or json.loads(lines[0]) != header):
        raise ValueError('悬浮窗诊断场次不匹配')
    rows = []
    previous = -1
    for line in lines[1:]:
        row = json.loads(line)
        if not _sample_ok(row, previous, MAX_BATTLE_MS + 1):
            raise ValueError('悬浮窗诊断采样无效')
        rows.append(row)
        previous = row['at_ms']
    return rows, size, bool(tail)


def _attach_overlay_diagnostics(snapshot, battle_path):
    """Only attach evidence for this exact decoder battle and receive window."""
    try:
        from yylogs.packet_records import timestamp
        battle_path = Path(battle_path)
        session, start = snapshot['session'], snapshot['start']
        if battle_path.parent.name != snapshot['battle_id'] or snapshot['battle_id'] != _battle_id(session, start):
            return snapshot
        header = {'schema': SCHEMA, 'session': session, 'start': start}
        rows, size, _ = _read_journal(battle_path.with_name(JOURNAL), header)
        end = timestamp(snapshot['end']) - timestamp(start)
        kept = [row for row in rows if row['at_ms'] < end]
        if kept:
            value = {'schema': SCHEMA, 'samples': kept,
                     'limit_reached': len(rows) == MAX_SAMPLES or size > MAX_BYTES - MAX_LINE}
            return {**snapshot, 'overlay_diagnostics': validate_overlay_diagnostics(value, end)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        pass  # Display evidence is optional, including on old capture sessions.
    return snapshot


def encode_packet_snapshot(snapshot, battle_path):
    from yylogs.battle_records import MAX_FILE
    enriched = _attach_overlay_diagnostics(snapshot, battle_path)
    raw = json.dumps(enriched, ensure_ascii=False, allow_nan=False).encode('utf8')
    if enriched is not snapshot and len(raw) > MAX_FILE:
        # Optional evidence must not make an otherwise loadable battle too big.
        return json.dumps(snapshot, ensure_ascii=False, allow_nan=False).encode('utf8')
    return raw


class OverlayJournal:
    """Append one small line on changes (or a heartbeat); never wait or fsync."""
    def __init__(self, *, background=False):
        self.path = None
        self.last = None
        self.count = self.size = 0
        self.unfinished = False
        self.retry_at = 0
        self.writer = (ThreadPoolExecutor(max_workers=1, thread_name_prefix='overlay-journal')
                       if background else None)
        self.pending = None
        self.closed = False

    def observe(self, reader, capture, dps_window, dps_value, buff_sample, *, now_ms=None):
        if (self.closed or capture not in ('preparing', 'recording') or reader.current_snapshot is None
                or (self.pending is not None and not self.pending.done())):
            return
        now = time.time() * 1000 if now_ms is None else now_ms
        if now < self.retry_at:
            return
        try:
            self._observe(reader, capture, dps_window, dps_value, buff_sample, now)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
                RecursionError, RuntimeError):
            self.retry_at = now + 2000

    def close(self):
        self.closed = True
        if self.writer is not None:
            # Let the one outstanding append finish without delaying the UI.
            self.writer.shutdown(wait=False)

    def _hydrate(self, path, header):
        self.path, self.last = None, None
        self.count = self.size = 0
        self.unfinished = False
        if path.exists():
            rows, self.size, self.unfinished = _read_journal(path, header)
            self.last, self.count = rows[-1] if rows else None, len(rows)
        self.path = path

    def _observe(self, reader, capture, dps_window, dps_value, buff_sample, now):
        from yylogs.packet_records import timestamp
        stats, latest, root = reader.current_snapshot, reader.latest, reader.folder
        source = stats.get('source') or {}
        session = source.get('sessionId')
        if source.get('mode') != 'live' or not isinstance(session, str) or not 0 < len(session) <= 160:
            return
        timer, clock = stats.get('battleTimer') or {}, stats.get('encounterClock') or {}
        # The DPS view can have no clock when its counter doesn't match yet.
        # Use the decoder timer for attribution in that case, not the last rows.
        start = timer.get('startObservedAt') if timer.get('phase') == 'active' else None
        if not isinstance(start, str) or not 0 < len(start) <= 64:
            return
        start_ms = timestamp(start)
        delta = now - start_ms
        if not 0 <= delta <= MAX_BATTLE_MS:
            return
        clock_start = clock.get('startObservedAt')
        if clock_start == start and clock.get('endObservedAt'):
            return
        clock_match = clock_start == start and (clock.get('source') or {}).get('sessionId') == session
        folder = latest.parent / 'battles' / _battle_id(session, start)
        path = folder / JOURNAL
        header = {'schema': SCHEMA, 'session': session, 'start': start}
        if path == self.path and (self.unfinished or self.count >= MAX_SAMPLES or self.size > MAX_BYTES - MAX_LINE):
            return
        members = dps_value['members']
        label = dps_value.get('message') or ('等待队员伤害数据' if not members else None)
        service = reader.service_message
        counters = 'none'
        if members:
            counters = 'this_battle' if dps_value.get('key') == (session, start) else 'other_or_held'
        row = {'at_ms': int(delta), 'capture': capture,
               'service': SERVICE_STATES.get(service, 'unknown') if isinstance(service, str) else 'unknown',
               'dps': {
                   'window': dps_window, 'label': label if label in DPS_LABELS else None, 'rows': len(members),
                   'counters': counters, 'clock': 'matching' if clock_match else 'different' if clock_start else 'missing',
                   'reason': reader.diagnostic_reason},
               'buff': buff_sample(latest, session, start_ms) if buff_sample else buff_state()}
        # Collect the widget evidence on the GUI thread. The writer receives
        # only the resolved capture context and plain data for this sample.
        if path == self.path and not self._needs_sample(row):
            return
        if self.writer is None:
            self._append(root, latest, path, header, row, now)
        else:
            self.pending = self.writer.submit(self._append, root, latest, path, header, row, now)

    def _needs_sample(self, row):
        previous = self.last['at_ms'] if self.last else -1
        if row['at_ms'] <= previous or (self.last and row['at_ms'] - previous < HEARTBEAT_MS
                and all(row[key] == self.last[key] for key in ('capture', 'service', 'dps', 'buff'))):
            return False
        return _sample_ok(row, previous, MAX_BATTLE_MS + 1)

    def _append(self, root, latest, path, header, row, now):
        try:
            self._write(root, latest, path, header, row)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
                RecursionError, RuntimeError):
            # An absent/locked/stale path cannot cause retries on every tick.
            self.retry_at = now + 2000

    def _write(self, root, latest, path, header, row):
        if path != self.path:
            self._check_path(root, latest, path.parent, path)
            self._hydrate(path, header)
        if (self.unfinished or self.count >= MAX_SAMPLES or self.size > MAX_BYTES - MAX_LINE
                or not self._needs_sample(row)):
            return
        prefix = b'' if self.size else _encode(header)
        data = _encode(row)
        if len(data) > MAX_LINE or self.size + len(prefix) + len(data) > MAX_BYTES:
            return
        self._check_path(root, latest, path.parent, path)
        # Exclusive creation and never recreate a journal removed after sealing.
        try:
            with path.open('r+b' if self.size else 'xb') as stream:
                if stream.seek(0, 2) != self.size:
                    self.path = None
                    return
                stream.write(prefix + data)
        except OSError:
            self.path = None
            raise
        self.size += len(prefix) + len(data)
        self.last = row
        self.count += 1

    @staticmethod
    def _check_path(root, latest, folder, path):
        sessions = root / 'packet/sessions'
        if (latest.parent.parent.parent != sessions or not folder.is_dir()
                or folder.resolve(strict=True) != folder or not _unlinked(folder) or not _unlinked(path)
                or not _unlinked(folder.parent) or (folder / 'record-link.json').exists()):
            raise ValueError('悬浮窗诊断不在当前采集战斗目录')
