"""Bounded local packet snapshots for the floating party damage meter."""
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from stat import IO_REPARSE_TAG_MOUNT_POINT, S_ISLNK
import time

from yylogs.packet_limits import MAX_BATTLE_SECONDS
from yylogs.shield_value import read_shield, reported_active

MAX_SNAPSHOT_BYTES = 1024 * 1024
# The publisher can finish a write after a poll starts, before JSON is read.
# Allow only a small overlap. This does not extend the stale-data cutoff.
READ_OVERLAP_SECONDS = .125
CAPTURE_INTERRUPTED = '采集中断，保留已采数据'


def _seconds(value):
    if not isinstance(value, str):
        raise ValueError('missing timestamp')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.utcoffset() is None:
        raise ValueError('timestamp has no timezone')
    return stamp.timestamp()


def _amount(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1e15


def _counter_timing(snapshot, *, running, now):
    """Return timing from an observed opening or a matched final settlement."""
    source = snapshot.get('source') or {}
    timer = snapshot.get('battleTimer') or {}
    health = snapshot.get('health') or {}
    session, npc = source.get('sessionId'), snapshot.get('npcNo')
    space = (snapshot.get('encounterScene') or {}).get('spaceHash')
    phase = timer.get('phase')
    settlement_only = phase == 'finalized' and timer.get('basis') == 'counter-confirmed-settlement'
    if (source.get('mode') != 'live' or not isinstance(session, str) or not 0 < len(session) <= 160
            or (not settlement_only and timer.get('basis') != 'counter-first-activity')
            or phase not in ('active', 'finalized')
            or timer.get('counterSequenceValid') is False
            or type(npc) is not int or npc <= 0 or timer.get('npcNo') != npc
            or timer.get('spaceHash') != space or health.get('gap')):
        return None
    timer_key = timer.get('key')
    prefix = session + ':'
    if not isinstance(timer_key, str) or not timer_key.startswith(prefix):
        return None
    ordinal = timer_key[len(prefix):]
    if not 0 < len(ordinal) <= 12 or not (ordinal.isascii() and ordinal.isdecimal()) or int(ordinal) == 0:
        return None
    start, end = timer.get('startObservedAt'), timer.get('endObservedAt')
    observed, lower = _seconds(snapshot.get('observedAt')), _seconds(start)
    if phase == 'active':
        if (not running or health.get('session') != 'valid' or health.get('status') != 'healthy'
                or health.get('stale') or end is not None
                or (time.time() if now is None else now) - observed > 5
                or not 0 < observed - lower <= MAX_BATTLE_SECONDS):
            return None
    else:
        duration = timer.get('durationSeconds')
        ended, settled = _seconds(end), _seconds(timer.get('settledAt'))
        if (health.get('session') not in ('valid', 'stopped')
                or health.get('status') not in ('healthy', 'stopped')
                or not lower < ended <= settled <= observed
                or not 0 < settled - lower <= MAX_BATTLE_SECONDS + 5
                or not _amount(duration) or not 0 < duration <= min(MAX_BATTLE_SECONDS, settled - lower + 5)):
            return None
    return ({'source': source, 'startObservedAt': start, 'endObservedAt': end},
            (int(ordinal), npc, space), observed)


def _active_formal_encounter(snapshot, *, running, now):
    """Whether a fresh live snapshot still belongs to its active formal clock."""
    source = snapshot.get('source') or {}
    clock = snapshot.get('encounterClock') or {}
    timer = snapshot.get('battleTimer') or {}
    scene = snapshot.get('encounterScene') or {}
    health = snapshot.get('health') or {}
    session, start = source.get('sessionId'), clock.get('startObservedAt')
    space = clock.get('spaceHash')
    if (not running or source.get('mode') != 'live' or not isinstance(session, str) or not session
            or (clock.get('source') or {}).get('sessionId') != session
            or not isinstance(start, str) or timer.get('phase') != 'active'
            or timer.get('startObservedAt') != start or clock.get('endObservedAt') is not None
            or timer.get('endObservedAt') is not None or timer.get('counterSequenceValid') is False
            or health.get('session') != 'valid' or health.get('status') != 'healthy'
            or health.get('stale') or health.get('gap')):
        return False
    scene_space = scene.get('spaceHash')
    if scene.get('present') is False:
        # A vanished scene is safe to treat as a temporary teardown only while
        # the old arena identity remains explicitly attached to this same clock.
        if not isinstance(space, str) or not space or scene_space != space:
            return False
    elif scene_space and space and scene_space != space:
        return False
    if timer.get('spaceHash') and space and timer['spaceHash'] != space:
        return False
    if (clock.get('npcNo') is not None and snapshot.get('npcNo') is not None
            and clock['npcNo'] != snapshot['npcNo']):
        return False
    if (timer.get('npcNo') is not None and snapshot.get('npcNo') is not None
            and timer['npcNo'] != snapshot['npcNo']):
        return False
    try:
        now = time.time() if now is None else now
        observed = _seconds(snapshot.get('observedAt'))
        packet_at = _seconds(snapshot.get('lastPacketObservedAt'))
        lower = _seconds(start)
        return (-READ_OVERLAP_SECONDS <= now - observed <= 5 and -READ_OVERLAP_SECONDS <= now - packet_at <= 5
                and 0 < observed - lower <= MAX_BATTLE_SECONDS and lower <= packet_at)
    except (ValueError, TypeError, OverflowError):
        return False

def _active_pull_clock(snapshot, *, running, now):
    """Active formal pull that already started counting but has no counter frame yet.

    The pipeline publishes the battle-state boundary immediately, while the
    server's first statistics frame usually arrives about a second later.  The
    boundary snapshot still carries the previous frame's observedAt/actors, so
    the time since the authoritative start must come from local receipt time.
    """
    source = snapshot.get('source') or {}
    clock = snapshot.get('encounterClock') or {}
    timer = snapshot.get('battleTimer') or {}
    scene = snapshot.get('encounterScene') or {}
    health = snapshot.get('health') or {}
    session, start = source.get('sessionId'), clock.get('startObservedAt')
    space = clock.get('spaceHash')
    if (not running or source.get('mode') != 'live' or not isinstance(session, str) or not session
            or (clock.get('source') or {}).get('sessionId') != session
            or not isinstance(start, str) or timer.get('phase') != 'active'
            or timer.get('startObservedAt') != start or timer.get('basis') != 'server-battle-state'
            or timer.get('endObservedAt') is not None or clock.get('endObservedAt') is not None
            or timer.get('counterSequenceValid') is False
            or health.get('session') != 'valid' or health.get('status') not in ('healthy', 'waiting')
            or health.get('gap')):
        return False
    scene_space = scene.get('spaceHash')
    if scene.get('present') is False:
        if not isinstance(space, str) or not space or scene_space != space:
            return False
    elif scene_space and space and scene_space != space:
        return False
    if timer.get('spaceHash') and space and timer['spaceHash'] != space:
        return False
    if (clock.get('npcNo') is not None and snapshot.get('npcNo') is not None
            and clock['npcNo'] != snapshot['npcNo']):
        return False
    if (timer.get('npcNo') is not None and snapshot.get('npcNo') is not None
            and timer['npcNo'] != snapshot['npcNo']):
        return False
    try:
        now = time.time() if now is None else now
        lower = _seconds(start)
        packet_at = _seconds(snapshot.get('lastPacketObservedAt'))
        return (-READ_OVERLAP_SECONDS <= now - packet_at <= 5 and lower <= packet_at
                and -READ_OVERLAP_SECONDS <= now - lower <= MAX_BATTLE_SECONDS)
    except (ValueError, TypeError, OverflowError):
        return False


def _counter_members(actors, names, elapsed, owner):
    if not isinstance(actors, list) or len(actors) > 500:
        raise ValueError('invalid party counters')
    result, seen = [], set()
    for actor in actors:
        entity = actor.get('idHash')
        damage = actor.get('damage')
        if (not isinstance(entity, str) or not 0 < len(entity) <= 160
                or entity in seen or not _amount(damage)):
            raise ValueError('invalid or duplicate party member')
        seen.add(entity)
        name = actor.get('name') or (names or {}).get(entity)
        if not isinstance(name, str) or not name.strip():
            name = ''
        result.append({'id': entity, 'name': name[:160] + (' · 本人' if entity == owner else ''), 'damage': damage,
                       'reported_name':name.strip()[:160],
                       'dps': damage / elapsed if elapsed is not None else None})
    # Timed rows get their names once, after observing both martial arts.
    if elapsed is None:
        from yylogs.skill_styles import party_labels
        party_labels(result,{r['id']:r['reported_name'] for r in result},owner,live=True)
    return result


def _live_boss(snapshot, clock=None):
    from yylogs.dungeon_identity import resolve_dungeon_identity
    clock = clock or {}
    context = clock.get('identityContext') or snapshot.get('encounterIdentity') or {}
    scene = snapshot.get('encounterScene') or {}
    space = clock.get('spaceHash') or scene.get('spaceHash')
    sid = context.get('dungeonSid') if not space or context.get('spaceHash') == space else None
    return resolve_dungeon_identity(sid, boss_group_id=snapshot.get('npcNo'))['boss_name']


def packet_party_dps(snapshot, names=None, *, now=None, running=True, archived=False, counter_clock=None):
    """Use one counter snapshot and its encounter clock; never sum snapshots."""
    source = snapshot.get('source') or {}
    clock = counter_clock if counter_clock is not None else snapshot.get('encounterClock') or {}
    session = source.get('sessionId')
    if (not isinstance(session, str) or not session
            or (clock.get('source') or {}).get('sessionId') != session):
        raise ValueError('snapshot and encounter sessions differ')
    start = clock.get('startObservedAt')
    observed = _seconds(snapshot.get('observedAt'))
    lower = _seconds(start)
    if observed < lower:
        raise ValueError('counter predates encounter')
    timer = snapshot.get('battleTimer') or {}
    matching_timer = timer.get('startObservedAt') == start
    finalized = matching_timer and timer.get('phase') == 'finalized'
    partial = archived and clock.get('endReason') in (
        'server-counter-scene-exit', 'scene-reset', 'space-data-reset', 'capture-stopped')
    end = clock.get('endObservedAt')
    elapsed = (_seconds(end) if archived else min(observed, _seconds(end))) - lower if end else observed - lower
    if finalized and _amount(timer.get('durationSeconds')) and timer['durationSeconds'] > 0:
        elapsed = timer['durationSeconds']
    if not 0 < elapsed <= MAX_BATTLE_SECONDS:
        raise ValueError('invalid encounter duration')
    actors = timer.get('finalActors') if finalized and not archived else snapshot.get('actors')
    result = _counter_members(actors, names, elapsed, snapshot.get('localActor'))
    health = snapshot.get('health') or {}
    stale = bool(health.get('stale') or health.get('gap')
                 or health.get('status') in ('invalid', 'stopped', 'failed'))
    stale = stale or (not running and not end and not finalized)
    stale = stale or (running and not end and not finalized
                      and (time.time() if now is None else now) - observed > 5)
    if (counter_clock is not None and finalized
            or partial and clock.get('endReason') == 'capture-stopped'):
        stale = False
    team_damage = math.fsum(row['damage'] for row in result)
    estimate = snapshot.get('rdEstimate') or {}
    from yylogs.rdps_model import MODEL
    rd_valid = (counter_clock is None and estimate.get('model') == MODEL and estimate.get('sessionId') == session
                and estimate.get('startObservedAt') == start and estimate.get('status') == 'estimated'
                and isinstance(estimate.get('givenDamage'), dict)
                and isinstance(estimate.get('takenDamage'), dict))
    from yylogs.skill_styles import snapshot_styles, infer_style_ids, style_caption, party_labels
    styles = snapshot_styles(snapshot, session, clock)
    for member in result:
        member['style_record_missing'] = bool(styles) and member['id'] not in styles
        member['style_observation'] = styles.get(member['id']) or infer_style_ids(())
        member['style'] = style_caption(member['style_observation'])
        amount = estimate['givenDamage'].get(member['id'], 0) if rd_valid else None
        taken = estimate['takenDamage'].get(member['id'], 0) if rd_valid else None
        member['rd_given_dps'] = amount / elapsed if _amount(amount) else None
        member['rd_taken_dps'] = taken / elapsed if _amount(taken) else None
        # Notifications can precede their server counter. Do not display an
        # adjusted value until the counter can contain the received gain.
        member['rdps_estimate'] = ((member['damage']-taken+amount)/elapsed
            if _amount(amount) and _amount(taken) and taken<=member['damage'] else None)
    boss = _live_boss(snapshot, clock)
    message = (CAPTURE_INTERRUPTED if partial and clock.get('endReason') == 'capture-stopped' else
               '已离场，未收到结算' if partial else '本场结束' if end or finalized else '数据暂停' if stale else
               '实时 DPS · 估算计时' if counter_clock is not None else '实时 DPS')
    party_labels(result,{r['id']:r['reported_name'] for r in result},snapshot.get('localActor'),live=True)
    return {'available': bool(result) and (counter_clock is None or team_damage > 0),
            'key': (session, start), 'duration': elapsed,
            'team_damage': team_damage, 'team_dps': team_damage / elapsed,
            'members': sorted(result, key=lambda row: (-row['dps'], row['id'])),
            'finished': bool(end or finalized), 'stale': stale,
            'partial': partial,
            'message': message, 'boss_name': boss}


class LivePartyDps:
    """Read only the selected capture's small public files, caching by stat."""
    def __init__(self):
        self.folder = None
        self.cache = {}
        self.latest = None
        self.last_good = None
        self.last_path = None
        self.newest = None
        self.formal_newest = None
        self.round = None
        self.counter_context = None
        self.counter_observed = None
        self.counter_discarded = None
        self.derived = None
        self.untimed = None
        self.starting = None
        self.current_snapshot = None
        self.resource_view = None
        self.diagnostic_reason = 'unavailable'
        self.service_message = None

    def _json(self, path, root):
        path = Path(path)
        info = path.lstat()
        if (S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == IO_REPARSE_TAG_MOUNT_POINT
                or not path.resolve(strict=True).is_relative_to(root)):
            raise ValueError('snapshot outside selected capture')
        if info.st_size > MAX_SNAPSHOT_BYTES:
            raise ValueError('snapshot too large')
        signature = (info.st_mtime_ns, info.st_ctime_ns, info.st_size)
        previous = self.cache.get(path)
        if previous is None or previous[0] != signature:
            with path.open('rb') as stream:
                raw = stream.read(MAX_SNAPSHOT_BYTES + 1)
            if len(raw) > MAX_SNAPSHOT_BYTES:
                raise ValueError('snapshot too large')
            value = json.loads(raw.decode('utf-8-sig'))
            if not isinstance(value, dict):
                raise ValueError('snapshot is not an object')
            self.cache[path] = (signature, value)
        return self.cache[path][1]

    def _derive(self, snapshot, identities, running, now, *, archived=False, counter_clock=None):
        clock = counter_clock if counter_clock is not None else snapshot.get('encounterClock') or {}
        timer = snapshot.get('battleTimer') or {}
        finalized = timer.get('phase') == 'finalized' and timer.get('startObservedAt') == clock.get('startObservedAt')
        expired = bool(running and not clock.get('endObservedAt') and not finalized
                       and (time.time() if now is None else now) - _seconds(snapshot.get('observedAt')) > 5)
        if (self.derived is not None and self.derived[0] is snapshot and self.derived[1] is identities
                and self.derived[2:5] == (running, expired, counter_clock)):
            return self.derived[5]
        names = {row['idHash']: row['name'] for row in identities or ()
                 if isinstance(row, dict) and isinstance(row.get('idHash'), str)
                 and isinstance(row.get('name'), str)}
        value = packet_party_dps(snapshot, names, now=now, running=running, archived=archived,
                                 counter_clock=counter_clock)
        self.derived = snapshot, identities, running, expired, counter_clock, value
        return value

    def _ended(self, root, key, now):
        latest, session, start = key
        capture = Path(latest).parent
        if (not capture.is_relative_to(root / 'packet/sessions') or capture.name != 'capture'
                or Path(latest).name != 'latest.json'):
            return None
        battle_id = sha256(f'{session}:{start}'.encode('utf8')).hexdigest()[:20]
        try:
            folder = capture / 'battles' / battle_id
            try:
                battle = self._json(folder / 'battle.json', root)
            except FileNotFoundError:
                # Autosave may already have transferred the sealed archive.
                if (root.parent.name, root.parent.parent.name) != ('manual_captures', 'logs_research'):
                    return None
                receipt = self._json(folder / 'record-link.json', root)
                record = receipt.get('record_id')
                if (receipt.get('schema') != 'yylogs.battle-log-receipt/1' or receipt.get('battle') != battle_id
                        or not isinstance(record, str) or not re.fullmatch(r'battle_[a-f0-9]{24}', record)):
                    return None
                store = root.parent.parent / 'yylogs_imported/battles'
                battle = self._json(store / record / 'packet_logs/battle.json', root.parent.parent)
                if battle['clock'].get('endReason') != 'capture-stopped':
                    return None
            clock = battle['clock']
            capture_stopped = clock.get('endReason') == 'capture-stopped'
            partial = capture_stopped or clock.get('endReason') in (
                'server-counter-scene-exit', 'scene-reset', 'space-data-reset')
            if (battle.get('id') != battle_id or battle.get('status') != ('interrupted' if partial else 'ended')
                    or (battle.get('source') or {}).get('sessionId') != session
                    or clock.get('startObservedAt') != start
                    or clock.get('endReason') not in ('server-battle-state', 'server-dungeon-finish', 'server-duration',
                                                      'server-counter-summary', 'server-counter-scene-exit',
                                                      'scene-reset', 'space-data-reset', 'capture-stopped')
                    or not 0 < _seconds(clock.get('endObservedAt')) - _seconds(start) <= MAX_BATTLE_SECONDS):
                return None
            snapshot = battle['statistics']
            if ((snapshot.get('source') or {}).get('sessionId') != session
                    or snapshot.get('encounterClock') != clock):
                return None
            timer = snapshot.get('battleTimer') or {}
            if capture_stopped:
                from yylogs.packet_battle_logs import is_sealed_capture_interruption
                if not is_sealed_capture_interruption(battle, self._json(capture / 'completion.json', root)):
                    return None
            elif partial:
                if (timer.get('phase') != 'interrupted' or timer.get('startObservedAt') != start
                        or timer.get('endObservedAt') != clock.get('endObservedAt')
                        or (clock.get('endReason') != 'server-counter-scene-exit' and
                            timer.get('endReason') != clock.get('endReason'))
                        or not isinstance(snapshot.get('actors'), list)):
                    return None
                if (clock.get('endReason') == 'server-counter-scene-exit' and
                        (timer.get('counterSequenceValid') is not True or
                         snapshot.get('actors') != timer.get('finalActors'))):
                    return None
                observed_at = _seconds(snapshot.get('observedAt'))
                ended_at = _seconds(clock.get('endObservedAt'))
                if not 0 <= ended_at - observed_at <= 5:
                    return None
            if clock.get('endReason') == 'server-counter-summary' and timer.get('counterSequenceValid') is not True:
                return None
            if (timer.get('phase') == 'finalized'
                    and timer.get('startObservedAt') == start
                    and timer.get('endObservedAt') != clock.get('endObservedAt')):
                return None
            value = self._derive(snapshot, battle.get('identities'), False, now, archived=True)
            return value if value['available'] else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            return None

    def poll(self, folder, state, *, backend='packet', now=None):
        value = self._poll(folder, state, backend=backend, now=now)
        ratios, recovery, numbers = self._boss_resources(value, state, now)
        shield, scope = self._shield, self._boss_scope
        if ratios == (None, None, None) and recovery is None and numbers == (None, None) and shield is None and not self._shield_marker:
            self.resource_view = None
            return value
        if self.resource_view is not None:
            old_value, old_ratios, old_recovery, old_numbers, view = self.resource_view
            if (old_value is value and old_ratios == ratios and old_recovery == recovery
                    and old_numbers == numbers and view.get('boss_shield') == shield
                    and view.get('boss_scope') == scope
                    and bool(view.get('shield_active')) == self._shield_marker):
                return view
        view = {**value, 'boss_resources': ratios, 'boss_scope': scope}
        if shield is not None:
            view['boss_shield'] = shield
        elif self._shield_marker:
            view['boss_shield'] = None
            view['shield_active'] = True
        if numbers != (None, None):
            view['boss_hp_numbers'] = numbers
        if recovery is not None:
            view['boss_qi_recovery'] = recovery
        self.resource_view = value, ratios, recovery, numbers, view
        return view

    def _boss_resources(self, value, state, now):
        # Boss updates can arrive before the first party counter. Read only the
        # bounded current snapshot, never a retained DPS view or battle archive.
        self._boss_scope = self._shield = None
        self._shield_marker = False
        missing = (None, None, None), None, (None, None)
        if state.get('state') not in ('preparing', 'recording', 'stopping'):
            return missing
        snapshot = self.current_snapshot or {}
        resources = snapshot.get('bossResources')
        if not isinstance(resources, dict):
            return missing
        try:
            source, scene, health = (snapshot.get(name) or {} for name in ('source', 'encounterScene', 'health'))
            session, start = source.get('sessionId'), resources.get('startObservedAt')
            space = resources.get('spaceHash')
            if (source.get('mode') != 'live' or not isinstance(session, str) or not session
                    or not space or scene.get('present') is not True or scene.get('spaceHash') != space
                    or health.get('session') != 'valid' or health.get('gap')
                    or health.get('status') not in ('healthy', 'waiting')):
                return missing
            started = _seconds(start)
            packet_at = _seconds(snapshot.get('lastPacketObservedAt'))
            now = time.time() if now is None else now
            age = now - packet_at
            if not -READ_OVERLAP_SECONDS <= age <= 5 or started > packet_at:
                return missing
            key = (str(self.latest), session, start)
            if (self.round and self.round[:2] == key[:2] and _seconds(self.round[2]) > started
                    or value.get('finished') and value.get('key') == key[1:]
                    or any(key == tuple(row) for name in ('saved_round_keys', 'discarded_round_keys')
                           for row in state.get(name, []) if isinstance(row, (list, tuple)))):
                return missing
            ratios = tuple(ratio if _amount(ratio) and ratio <= 1 else None
                           for ratio in (resources.get('hp'), resources.get('virtualHp'),
                                         resources.get('qi')))

            def number_pair(current_key, max_key):
                current, maximum = resources.get(current_key), resources.get(max_key)
                if _amount(current) and _amount(maximum) and 0 < maximum and current <= maximum:
                    return (float(current), float(maximum))
                return None

            numbers = (number_pair('hpCurrent', 'hpMax') if ratios[0] is not None else None,
                       number_pair('virtualHpCurrent', 'virtualHpMax') if ratios[1] is not None else None)
        except (ValueError, TypeError, AttributeError, OverflowError):
            return missing
        if state.get('state') == 'recording':
            self._boss_scope = (*key, space, snapshot.get('npcNo'))
            self._shield = read_shield(resources)
            self._shield_marker = self._shield is None and reported_active(resources)
        recovery = resources.get('qiRecovery')
        if isinstance(recovery, dict) and ratios[2] in (None, 0):
            try:
                depleted = _seconds(recovery.get('startedAt'))
                duration = recovery.get('durationSeconds')
                # 官方 0.5.7 BossQi：基础 10 秒 + 200172（≤20 层）/ 200173（≤10 层）× 0.2 秒 → 最长 14 秒
                if (started <= depleted <= packet_at and _amount(duration) and 10 <= duration <= 14
                        and now < depleted + duration):
                    return ratios, (depleted, duration), numbers
            except (ValueError, TypeError, OverflowError):
                pass
        return ratios, None, numbers

    def _poll(self, folder, state, *, backend='packet', now=None):
        self.current_snapshot = None
        self.diagnostic_reason = 'unavailable'
        self.service_message = None
        empty = {'available': False, 'members': [], 'duration': None,
                 'message': '等待战斗数据', 'finished': False, 'stale': False}
        root = Path(folder).resolve() if folder else None
        if root != self.folder:
            previous = self.folder
            self.folder, self.cache = root, {}
            self.latest, self.derived, self.untimed = None, None, None
            if (root is None or previous is None or root.parent != previous.parent
                    or not (self.last_good and self.last_good['finished'])):
                self.last_good = self.last_path = self.newest = self.round = None
                self.formal_newest = self.counter_context = self.counter_observed = self.counter_discarded = None
                self.starting = None
        if root is None or backend != 'packet':
            return empty
        saved = {tuple(key) for key in state.get('saved_round_keys', [])
                 if isinstance(key, (list, tuple)) and len(key)==3 and all(isinstance(part,str) for part in key)}
        discarded = {tuple(key) for key in state.get('discarded_round_keys', [])
                     if isinstance(key, (list, tuple)) and len(key)==3 and all(isinstance(part,str) for part in key)}
        if self.counter_context is not None and self.round in discarded:
            self.counter_discarded = self.round
        if self.counter_discarded is not None:
            discarded.add(self.counter_discarded)
        if self.last_good and self.round in discarded:
            self.last_good = None

        def remember(value, key, *, retain_missing=False):
            if value and value['available'] and value is not self.last_good:
                if self.last_good and self.round == key:
                    old = {row['id']: row['damage'] for row in self.last_good['members']}
                    new = {row['id']: row['damage'] for row in value['members']}
                    missing = old.keys() - new.keys()
                    if (missing and not retain_missing
                            or any(member in new and new[member] < damage - max(.01, damage * 1e-9)
                                   for member, damage in old.items())):
                        return
                    # Some final summaries omit one skill row while retaining
                    # all ten damage rows. Preserve a previously confirmed pair
                    # only for this exact session, pull and actor. An explicit
                    # current skill row (even truncated) supersedes history.
                    if any(row.get('style_record_missing') for row in value['members']):
                        prior = {r['id']:r for r in self.last_good['members']}
                        for row in value['members']:
                            if not row.get('style_record_missing'):
                                continue
                            earlier = prior.get(row['id']) or {}
                            obs = earlier.get('style_observation') or {}
                            if len(obs.get('styles',())) == 1 and not obs.get('truncated'):
                                row.update(style=earlier['style'], style_observation={**obs, 'retained':True})
                                if row.get('name_source')=='unknown' and earlier.get('name_source')=='martial':
                                    row.update(name=earlier['name'], name_source='martial')
                    if missing:
                        elapsed = value.get('duration')
                        if not _amount(elapsed) or elapsed <= 0:
                            return
                        current = {row['id']: row for row in value['members']}
                        previous = {row['id']: row for row in self.last_good['members']}
                        for member in missing:
                            departed = dict(previous[member])
                            departed['dps'] = departed['damage'] / elapsed
                            departed['counter_departed'] = True
                            departed['rd_given_dps'] = departed['rd_taken_dps'] = departed['rdps_estimate'] = None
                            current[member] = departed
                        value['members'] = sorted(current.values(), key=lambda row: (-row['dps'], row['id']))
                        value['team_damage'] = math.fsum(row['damage'] for row in value['members'])
                        value['team_dps'] = value['team_damage'] / elapsed
                        value['message'] = '实时 DPS · 队员数据暂缺，保留已采数值'
                self.last_good, self.last_path = value, key[0]

        def hold(message, *, archive=True):
            if self.round in discarded:
                self.diagnostic_reason = 'discarded'
                return {**empty, 'message': '本场已清除，等待下一场'}
            if archive and self.round:
                remember(self._ended(root, self.round, now), self.round)
            if not self.last_good:
                return empty
            if (self.last_path, *self.last_good['key']) in saved:
                message = ('已保存部分记录，未收到结算' if self.last_good.get('partial') else
                           '本场已保存，等待下一场战斗')
                if self.last_good['message'] != message:
                    self.last_good = {**self.last_good, 'finished': True, 'stale': False,
                                      'message': message}
            if self.last_good['finished']:
                return self.last_good
            return {**self.last_good, 'stale': True, 'message': message}

        def observe_start(key, counter=None):
            stamp = _seconds(key[2])
            if self.round == key and self.counter_context == counter:
                return True
            same_capture = self.round is not None and self.round[:2] == key[:2]
            if counter is not None and same_capture and self.counter_context is not None:
                if counter[0] <= self.counter_context[0] or self.round == key:
                    return False
            # A newly seen official start can predate the first observed damage.
            takes_over = (counter is None and self.counter_context is not None and same_capture
                          and (self.formal_newest is None or stamp > self.formal_newest))
            if not takes_over and self.newest is not None and stamp <= self.newest:
                return False
            self.newest = stamp if self.newest is None else max(stamp, self.newest)
            if counter is None:
                self.formal_newest = stamp
            self.last_good = None
            self.round = key
            self.counter_context, self.counter_observed = counter, None
            self.cache = {path: row for path, row in self.cache.items() if path.name != 'battle.json'}
            return True

        def party_names(latest, session):
            try:
                identity = self._json(latest.with_name('identities.json'), latest.parent)
            except (OSError, ValueError):
                return None
            if (identity.get('source') or {}).get('sessionId') == session:
                return identity.get('names')
            return None

        # The worker can see the next Boss pull before any DPS counter exists.
        marker = state.get('latest_round_key')
        if (isinstance(marker, (list, tuple)) and len(marker) == 3
                and all(isinstance(part, str) for part in marker)
                and Path(marker[0]).is_relative_to(root / 'packet/sessions')):
            try:
                observe_start(tuple(marker))
            except (ValueError, OverflowError):
                pass
        try:
            service = self._json(root / 'packet/service.json', root)
            self.service_message = service.get('message')
            latest = Path(service['latestPath'])
            if latest.name != 'latest.json' or latest.parent.name != 'capture':
                raise ValueError('invalid public snapshot path')
            if (not latest.is_absolute() or not latest.is_relative_to(root / 'packet/sessions')
                    or not latest.resolve().is_relative_to(root / 'packet/sessions')):
                raise ValueError('snapshot outside packet sessions')
            if latest != self.latest:
                self.cache = {path: row for path, row in self.cache.items()
                              if path == root / 'packet/service.json'}
                self.latest = latest
            try:
                pull = self._json(latest.with_name('latest-pull.json'), root)
                pull_session = (pull.get('source') or {}).get('sessionId')
                if isinstance(pull_session, str) and pull_session:
                    observe_start((str(latest), pull_session, pull.get('startObservedAt')))
            except (OSError, ValueError, TypeError, AttributeError, OverflowError):
                pass
            snapshot = self._json(latest, root)
            self.current_snapshot = snapshot
            session = (snapshot.get('source') or {}).get('sessionId')
            clock = snapshot.get('encounterClock') or {}
            scene = snapshot.get('encounterScene') or {}
            start = clock.get('startObservedAt')
            running = state.get('state') in ('preparing', 'recording', 'stopping')
            counter_timing = (_counter_timing(snapshot, running=running, now=now)
                              if not start else None)
            retain_live_members = _active_formal_encounter(snapshot, running=running, now=now)
            if counter_timing is not None:
                counter_timer = snapshot.get('battleTimer') or {}
                retain_live_members = (counter_timer.get('phase') == 'active'
                                       and counter_timer.get('endObservedAt') is None)
            if scene.get('present') is False and not retain_live_members:
                self.diagnostic_reason = 'scene_absent'
                return hold('本场数据暂存中，等待战斗状态')
            if not start:
                self.diagnostic_reason = 'clock_missing'
                timing = counter_timing or _counter_timing(snapshot, running=running, now=now)
                if timing is None:
                    if (not self.last_good and running and (snapshot.get('counterProgress') is True
                            or snapshot.get('identityCounter') is True)
                            and snapshot.get('statisticMethod') == 779606888
                            and (snapshot.get('source') or {}).get('mode') == 'live'
                            and (snapshot.get('battleTimer') or {}).get('phase') in ('unknown', 'waiting')
                            and (snapshot.get('health') or {}).get('session') == 'valid'
                            and (snapshot.get('health') or {}).get('status') == 'healthy'
                            and not (snapshot.get('health') or {}).get('gap')
                            and not (snapshot.get('health') or {}).get('stale')
                            and -READ_OVERLAP_SECONDS <= (time.time() if now is None else now) - _seconds(snapshot.get('observedAt')) <= 5):
                        identities = party_names(latest, session)
                        if self.untimed is not None and self.untimed[0] is snapshot and self.untimed[1] is identities:
                            self.diagnostic_reason = 'counter_without_timer'
                            return self.untimed[2]
                        names = {a['idHash']: a['name'] for a in identities or () if isinstance(a, dict)
                                 and isinstance(a.get('idHash'), str) and isinstance(a.get('name'), str)}
                        rows = _counter_members(snapshot.get('actors'), names, None, snapshot.get('localActor'))
                        boss = _live_boss(snapshot)
                        if (rows and (snapshot.get('counterProgress') is True or boss or
                                     any(row.get('name') or row.get('idHash') in names
                                         for row in snapshot.get('actors', [])))):
                            self.diagnostic_reason = 'counter_without_timer'
                            value = {**empty, 'available': True, 'team_damage': math.fsum(a['damage'] for a in rows),
                                     'team_dps': None, 'members': sorted(rows, key=lambda a: (-a['damage'], a['id'])),
                                     'boss_name': boss,
                                     'message': '实时伤害 · 开战时间未确认'}
                            self.untimed = snapshot, identities, value
                            return value
                    if not self.last_good and (snapshot.get('battleTimer') or {}).get('phase') == 'unknown':
                        return {**empty, 'message': '已收到计数，等待识别开战'}
                    return hold('数据暂停' if self.counter_context is not None else '连接恢复中，暂存上一场数据')
                counter_clock, counter, observed = timing
                key = (str(latest), session, counter_clock['startObservedAt'])
                if self.round == key and self.counter_context == counter and self.counter_observed is not None:
                    if (observed < self.counter_observed or self.last_good and self.last_good['finished']
                            and not counter_clock['endObservedAt']):
                        return hold('数据暂停', archive=False)
                self.diagnostic_reason = 'invalid_counters'
                value = self._derive(snapshot, party_names(latest, session), running, now, counter_clock=counter_clock)
                if not value['available']:
                    self.diagnostic_reason = 'no_party'
                    return hold('连接恢复中，暂存上一场数据')
                self.diagnostic_reason = 'clock_missing'
                if not observe_start(key, counter):
                    return hold('连接恢复中，暂存上一场数据')
                if key in discarded:
                    self.counter_discarded = key
                    return hold('本场已清除，等待下一场', archive=False)
                self.diagnostic_reason = 'counter_timer'
                remember(value, key, retain_missing=retain_live_members)
                if self.last_good is value:
                    self.counter_observed = observed
                    return value
                return hold('数据暂停', archive=False)
            if (scene.get('spaceHash') and clock.get('spaceHash') != scene['spaceHash']
                    or clock.get('npcNo') is not None and snapshot.get('npcNo') is not None
                       and clock['npcNo'] != snapshot['npcNo']):
                self.diagnostic_reason = 'clock_mismatch'
                return hold('本场数据暂存中，等待战斗状态')
            key = (str(latest), session, start)
            if (not session or (clock.get('source') or {}).get('sessionId') != session
                    or _seconds(snapshot.get('observedAt')) < _seconds(start)):
                if (session and (clock.get('source') or {}).get('sessionId') == session
                        and _seconds(snapshot.get('observedAt')) < _seconds(start)
                        and _active_pull_clock(snapshot, running=running, now=now)):
                    # 开战首帧：计数包要等服务器下一帧统计（约 1 秒后），但服务器开打时刻已经确认。
                    # 先把旧场读数清掉，用本机时间减开打时刻直接起表，等第一帧计数到了再无缝接上。
                    if key in discarded:
                        self.last_good = None
                        self.diagnostic_reason = 'discarded'
                        return {**empty, 'message': '本场已清除，等待下一场'}
                    if not observe_start(key):
                        self.diagnostic_reason = 'clock_mismatch'
                        return hold('本场数据暂存中，等待战斗状态')
                    self.diagnostic_reason = 'pull_clock'
                    if self.starting is not None and self.starting[0] is snapshot and self.starting[1] == key:
                        return self.starting[2]
                    now = time.time() if now is None else now
                    duration = max(0.0, min(now - _seconds(start), MAX_BATTLE_SECONDS))
                    value = {**empty, 'key': (session, start), 'duration': duration,
                             'team_damage': 0.0, 'team_dps': None, 'counting': True,
                             'boss_name': _live_boss(snapshot, clock),
                             'message': '已开战 · 计时中，等待伤害统计'}
                    self.starting = snapshot, key, value
                    return value
                self.diagnostic_reason = 'clock_mismatch'
                return hold('本场数据暂存中，等待战斗状态')
            if not observe_start(key):
                self.diagnostic_reason = 'clock_mismatch'
                return hold('本场数据暂存中，等待战斗状态')
            if key in discarded:
                self.last_good = None
                self.diagnostic_reason = 'discarded'
                return {**empty, 'message': '本场已清除，等待下一场'}
            timer = snapshot.get('battleTimer') or {}
            is_saved = key in saved
            finalized = timer.get('startObservedAt') == start and timer.get('phase') == 'finalized'
            self.diagnostic_reason = 'saved' if is_saved else 'data'
            if (snapshot.get('health') or {}).get('session') == 'invalid':
                return hold(CAPTURE_INTERRUPTED)
            if clock.get('endObservedAt') or finalized or is_saved or (self.last_good and self.last_good['finished']):
                ended = self._ended(root, key, now)
                if ended is not None:
                    remember(ended, key)
                    return hold('本场数据暂存中，等待战斗状态', archive=False)
                if (self.last_good and self.last_good['finished'] and not finalized
                        or is_saved and not (clock.get('endObservedAt') or finalized)):
                    return hold('本场数据暂存中，等待战斗状态', archive=False)
                if clock.get('endReason') in ('scene-reset', 'capture-stopped') or timer.get('phase') == 'interrupted':
                    return hold('本场数据暂存中，等待战斗状态', archive=False)
            self.diagnostic_reason = 'invalid_counters'
            value = self._derive(snapshot, party_names(latest, session), running, now)
            self.diagnostic_reason = 'no_party' if not value['available'] else 'saved' if is_saved else 'data'
            remember(value, key, retain_missing=retain_live_members and not is_saved
                     and not clock.get('endObservedAt') and not finalized)
            if self.last_good is value and not is_saved:
                return value
            return hold('本场数据暂存中，等待战斗状态', archive=False)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return hold('数据暂停')
