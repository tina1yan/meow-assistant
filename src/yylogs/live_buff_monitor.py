"""Read bounded, display-only Buff and Boss Debuff state for the current capture."""
from dataclasses import dataclass, replace
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import time

from yylogs.game_names import BUFF_DISPLAY_ALIASES, catalog, identifier
from yylogs.observation_preferences import (OWN_NAME_CONFLICT, OWN_NAME_WAITING, character_name,
                                            observed_character_name)


BUFF_SLOTS = {
    'lin': ('增伤·霖', frozenset({1058032}), 'accent_text'),
    'drum': ('烁鼓', frozenset({200216, 200228, 200229, 200230, 240000094}), 'warn'),
    # 官方 0.5.7 overlay-buffs：崩解两档（10245311/21 最高 3 层，10245331/32 最高 5 层）
    'bengjie': ('崩解', frozenset({10245311, 10245321, 10245331, 10245332}), 'primary'),
    # 官方 0.5.7 cooldownEstimates：四时无常调息 10208233（真实冷却优先，否则 30 秒估算）
    'sishi': ('四时无常调息', frozenset({10208233}), 'warn'),
    'yinyang': (BUFF_DISPLAY_ALIASES[98752], frozenset({98752}), 'hps'),
    'blood': ('血祭', frozenset({1870156}), 'hp'),
    'pohe-control': ('破核·首控', frozenset({1002148}), 'primary'),
    'pohe-team': ('破核·全队', frozenset({1002149}), 'primary'),
    # 常见通用自身 Buff（实战胜率最高的几类；旧默认全选配置会自动升级并启用）
    'qiangren': ('强韧', frozenset({431000}), 'primary'),
    'qishi': ('起势', frozenset({1055004}), 'warn'),
    'zengshang': ('增伤', frozenset({1058031}), 'accent_text'),
    'buzhihan': ('不知寒', frozenset({120012, 120013}), 'hps'),
}
PREVIOUS_DEFAULT_PRESETS = frozenset({
    'lin', 'drum', 'bengjie', 'sishi', 'yinyang', 'blood', 'pohe-control', 'pohe-team',
})
PRESET_BY_ID = {buff_id: slot for slot, (_, ids, _) in BUFF_SLOTS.items() for buff_id in ids}
# Target Debuff IDs from the verified Buff catalog. Use the periodic Buff
# entries for 爆燃/暗灼, not skill, damage-point, or internal trigger IDs.
BOSS_DEBUFF_PRESETS = {
    'burn': ('爆燃', (230003201, 230003202, 1162511, 1162512)),
    'dark-burn': ('暗灼', (230003203,)),
    'qingyimei': ('青衣魅', (10204212, 10204214, 10204218)),
    'vulnerability': ('易伤', (200100,)),
    'qi-imbalance': ('真气失衡', (200200, 1160646, 1163508)),
}
DEFAULT_BOSS_DEBUFF_PRESETS = ('qingyimei', 'vulnerability', 'qi-imbalance')
# The remaining common suggestions are still available as exact-ID choices.
BOSS_SUGGESTIONS = {
    221005: '离猎', 221004: '步乱', 10245461: '断石',
    10250131: '幻鸣', 200176: '惧刃', 200172: '气竭层数标记', 200173: '气竭层数标记',
}
BOSS_NAME_HINTS = {
    **BOSS_SUGGESTIONS,
    **{buff_id: name for name, ids in BOSS_DEBUFF_PRESETS.values() for buff_id in ids},
}
SELECTION_KEY = 'buff_monitor_selection'
SELECTION_FILE = 'buff-monitor-selection.json'
MAX_CUSTOM_BUFFS = 24
MAX_BOSS_DEBUFFS = 24
MAX_BUFF_ID = (1 << 53) - 1  # Exact integer on both the Python and Node sides.
SNAPSHOT_NAME = 'live-buffs.json'
MAX_BYTES = 384 * 1024
MAX_ROWS = 192  # Independent budgets: 128 preset and 64 custom instances.
MAX_PARTY_NAMES = 500
MAX_SNAPSHOT_AGE_MS = 4500
MAX_DURATION_SECONDS = 86400
MAX_FUTURE_MS = 2000
BUFF_COLOR = re.compile(r'#[0-9a-fA-F]{6}')


def custom_slot(buff_id):
    return f'custom:{buff_id}'


def boss_slot(buff_id):
    return f'boss:{buff_id}'


def boss_preset_color_key(slot):
    return f'boss-preset:{slot}'


def boss_preset_colors(presets, colors):
    return {boss_slot(buff_id): color for slot in presets
            if (color := colors.get(boss_preset_color_key(slot)))
            for buff_id in BOSS_DEBUFF_PRESETS[slot][1]}


def normalize_buff_color(value):
    return value.lower() if isinstance(value, str) and BUFF_COLOR.fullmatch(value) else None


def _buff_names():
    try:
        names, debuffs = {}, dict(BOSS_NAME_HINTS)
        for (kind, buff_id), row in catalog().items():
            if kind == 'buff':
                name = BUFF_DISPLAY_ALIASES.get(buff_id, row['name'].strip())
                names[buff_id] = name
                if row['configuration_verified'] and row.get('buff_estimate') == 2:
                    debuffs.setdefault(buff_id, name)
        return names, debuffs
    except (OSError, ValueError, TypeError, KeyError):
        return {}, dict(BOSS_NAME_HINTS)  # Exact ID entry still works.


@lru_cache(maxsize=1)
def request_buff_names():
    """Lazy, shared name index; don't load the full catalog on GUI startup."""
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='buff-name-index')
    future = pool.submit(_buff_names)
    pool.shutdown(wait=False)
    return future


from yylogs.rules_store import register_cache_clearer as _register_rule_cache_clearer
_register_rule_cache_clearer(request_buff_names.cache_clear)


def buff_search(query, names, *, limit=40, boss=False):
    query = query.strip().casefold()
    if not query:
        return list(BOSS_SUGGESTIONS)[:limit] if boss else []
    if query.isascii() and query.isdecimal():
        buff_id = identifier(query)
        return [buff_id] if buff_id is not None and 0 < buff_id <= MAX_BUFF_ID else []
    # Include the readable preset labels even when their raw names are generic.
    matches = []
    source = (names or BOSS_NAME_HINTS) if boss else names
    for buff_id, name in source.items():
        if not boss and buff_id in PRESET_BY_ID:
            continue
        name = name.casefold()
        if query in name:
            matches.append((0 if name == query else 1 if name.startswith(query) else 2, name, buff_id))
    if not boss:
        for name, ids, _ in BUFF_SLOTS.values():
            norm = name.casefold()
            if query in norm:
                matches.append((0 if norm == query else 1 if norm.startswith(query) else 2, norm, min(ids)))
    return [buff_id for _, _, buff_id in sorted(matches)[:limit]]


def buff_title(buff_id, names, *, boss=False):
    if boss:
        return BOSS_NAME_HINTS.get(buff_id) or names.get(buff_id, f'Debuff #{buff_id}')
    preset = PRESET_BY_ID.get(buff_id)
    return BUFF_SLOTS[preset][0] if preset else names.get(buff_id, f'Buff #{buff_id}')


def _watch_ids(value, limit, *, exclude=()):
    selected = {}
    for buff_id in value if isinstance(value, list) else ():
        if type(buff_id) is int and 0 < buff_id <= MAX_BUFF_ID and buff_id not in exclude:
            selected[buff_id] = None
            if len(selected) >= limit:
                break
    return tuple(selected)


def _boss_watch_ids(exact_ids, presets):
    # An already selected exact ID remains selected if its preset is unchecked.
    return tuple(dict.fromkeys(
        (*exact_ids, *(buff_id for slot in presets for buff_id in BOSS_DEBUFF_PRESETS[slot][1]))))


@dataclass(frozen=True)
class BuffSelection:
    """Explicit selection; preference loading supplies defaults for unset fields."""
    presets: tuple = tuple(BUFF_SLOTS)
    custom_ids: tuple = ()
    boss_ids: tuple = ()
    boss_presets: tuple = ()
    # Local display overrides. These never enter worker selection or archives.
    colors: tuple[tuple[str, str], ...] = ()

    @property
    def enabled(self):
        return bool(self.presets or self.custom_ids or self.boss_ids or self.boss_presets)

    @property
    def boss_watch_ids(self):
        return _boss_watch_ids(self.boss_ids, self.boss_presets)

    def with_colors(self, values):
        keys = (*BUFF_SLOTS, *map(custom_slot, self.custom_ids), *map(boss_slot, self.boss_ids),
                *map(boss_preset_color_key, BOSS_DEBUFF_PRESETS))
        values = values if isinstance(values, dict) else {}
        return replace(self, colors=tuple((key, color) for key in keys
                                         if (color := normalize_buff_color(values.get(key)))))

    @classmethod
    def from_preferences(cls, value):
        if not isinstance(value, dict):
            return cls(boss_presets=DEFAULT_BOSS_DEBUFF_PRESETS)
        presets = value.get('presets')
        if not isinstance(presets, list):
            presets = list(BUFF_SLOTS)
        elif set(presets) == PREVIOUS_DEFAULT_PRESETS:
            # 上一版仍保持默认全选的配置：补齐新增的通用自身 Buff 槽位。
            presets = list(BUFF_SLOTS)
        boss_ids = _watch_ids(value.get('boss_ids'), MAX_BOSS_DEBUFFS)
        requested = value.get('boss_presets', ())
        boss_presets = []
        if isinstance(requested, (list, tuple)):
            for slot in BOSS_DEBUFF_PRESETS:
                # Keep all legacy explicit IDs even when preferences were
                # edited by hand. Never enable only part of a preset.
                if slot in requested and len(_boss_watch_ids(
                        boss_ids, (*boss_presets, slot))) <= MAX_BOSS_DEBUFFS:
                    boss_presets.append(slot)
        selection = cls(tuple(slot for slot in BUFF_SLOTS if slot in presets),
                        _watch_ids(value.get('custom_ids'), MAX_CUSTOM_BUFFS, exclude=PRESET_BY_ID),
                        boss_ids, tuple(boss_presets))
        return selection.with_colors(value.get('colors'))

    @classmethod
    def load(cls, path):
        from yylogs.observation_preferences import preferences
        try:
            return cls.from_preferences(preferences({'_ui_preferences_path': path}).get(SELECTION_KEY))
        except RecursionError:
            return cls.from_preferences(None)

    def save(self, path):
        from yylogs.observation_preferences import save_preference
        value = {'presets': list(self.presets), 'custom_ids': list(self.custom_ids),
                 'boss_ids': list(self.boss_ids), 'boss_presets': list(self.boss_presets)}
        if self.colors:
            value['colors'] = dict(self.colors)
        save_preference({'_ui_preferences_path': path}, SELECTION_KEY, value)

    def write_capture_selection(self, folder):
        from yylogs.manual_recording import atomic_json
        # This is a display-only input beside request.json, never a ledger or a
        # transport instruction. No capture directory is created by the picker.
        folder = Path(folder)
        path = folder / SELECTION_FILE
        if (not folder.is_dir() or folder.is_symlink() or folder.is_junction()
                or path.is_symlink() or path.is_junction()):
            raise ValueError('无效的 Buff 监控设置路径')
        value = {'schemaVersion': 1, 'customBuffIds': list(self.custom_ids)}
        boss_ids = self.boss_watch_ids
        if len(boss_ids) > MAX_BOSS_DEBUFFS:
            raise ValueError('Boss Debuff 监控 ID 超出上限')
        if boss_ids:
            value['bossBuffIds'] = list(boss_ids)
        atomic_json(path, value)


def _finite(value):
    return type(value) in (float, int) and abs(value) < 1e16 and math.isfinite(value)


def _id(value):
    return isinstance(value, str) and 0 < len(value) <= 160


def _active_timing(row, now):
    expires, until, seconds = (row.get(key) for key in
                               ('expiresAt', 'visibleUntil', 'durationSeconds'))
    # Don't turn an unverified/conflicting deadline into a running countdown.
    if (_finite(expires) and _finite(until) and expires == until
            and _finite(seconds) and 0 < seconds <= MAX_DURATION_SECONDS
            and 0 < expires - now <= seconds * 1000 + MAX_FUTURE_MS):
        return {'id': row['buffNo'], 'duration': seconds, 'expires': expires}
    return None


def _active_display(row, now):
    stacks = row.get('stacks')
    stack = {'stacks': stacks} if type(stacks) is int and 0 < stacks <= MAX_BUFF_ID else {}
    if row.get('stackOnly') is True:
        if stack and all(row.get(key) is None for key in ('expiresAt', 'visibleUntil', 'durationSeconds')):
            return {'id': row['buffNo'], 'duration': None, 'expires': None, **stack}
        return None
    timing = _active_timing(row, now)
    return {**timing, **stack} if timing is not None else None


def _provider_name(value):
    if _id(value) and not any(ord(char) < 32 or ord(char) == 127 for char in value):
        return value.strip() or None
    return None


class LiveBuffReader:
    def __init__(self, preferences_path=None, selection=None):
        self.selection = selection if selection is not None else BuffSelection.load(preferences_path)
        self.root = self.latest = None
        self.cache = {}
        self.display_evidence = {}
        self.display_source = None
        self.section_statuses = (None, None)

    def _read(self, path, root):
        path = Path(path)
        if not path.resolve().is_relative_to(root) or path.is_symlink() or path.is_junction():
            raise ValueError('Invalid Buff snapshot path')
        info = path.stat()
        if info.st_size > MAX_BYTES or not path.is_file():
            raise ValueError('Invalid Buff snapshot size or type')
        signature = (info.st_mtime_ns, info.st_size, info.st_ino)
        cached = self.cache.get(path)
        if cached is None or cached[0] != signature:
            with path.open('rb') as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError('Buff snapshot exceeds size limit')
            value = json.loads(data.decode('utf-8-sig'))
            if not isinstance(value, dict):
                raise ValueError('Invalid Buff snapshot object')
            self.cache[path] = signature, value
        return self.cache[path][1]

    @staticmethod
    def _resolve_own(snapshot):
        # Names include the current party and any named Buff recipients; even
        # a teammate without an active Buff can make a name ambiguous.
        names = snapshot.get('actorNames')
        if not isinstance(names, dict) or len(names) > MAX_PARTY_NAMES + MAX_ROWS + 1:
            names = {}
        role = snapshot.get('localCharacter')
        if role == {'conflict': True} or snapshot.get('status') == 'ambiguous':
            return None, 'conflict', OWN_NAME_CONFLICT
        from yylogs.observation_preferences import observed_counter_actor
        actor = observed_counter_actor(role)
        if actor is not None:
            if actor == snapshot.get('bossActor'):
                return None, 'conflict', OWN_NAME_CONFLICT
            return actor, 'automatic', None
        name = observed_character_name(role)
        if name is None:
            return None, 'missing', OWN_NAME_WAITING
        matches = [actor for actor, label in names.items()
                   if _id(actor) and character_name(label) == name]
        if len(matches) > 1:
            return None, 'conflict', OWN_NAME_CONFLICT
        if not matches:
            return None, 'missing', OWN_NAME_WAITING
        return matches[0], 'automatic', None

    def poll(self, folder, state, *, now=None):
        """Returns absolute deadlines in ms, never extrapolated from last poll."""
        return self.present_snapshot(self.read_snapshot(folder, state), now=now)

    def read_snapshot(self, folder, state):
        """Read and cache the public files without touching the display state."""
        if not folder or state not in ('preparing', 'recording'):
            return None, None, '未采集' if state != 'stopping' else '正在停止采集', 'not_ready'
        try:
            root = Path(folder).resolve()
            if root != self.root:
                self.root, self.latest, self.cache = root, None, {}
            service_path = root / 'packet/service.json'
            service = self._read(service_path, root)
            if service.get('message') not in ('采集已就绪', '采集启动中'):
                recovering = service.get('message') in ('正在恢复采集', '等待采集恢复')
                return (None, None, '等待采集恢复' if recovering else '等待采集就绪',
                        'recovering' if recovering else 'not_ready')
            latest = Path(service['latestPath'])
            sessions = root / 'packet/sessions'
            if (not latest.is_absolute() or latest.name != 'latest.json'
                    or latest.parent.name != 'capture' or latest.parent.parent.parent != sessions
                    or not latest.resolve().is_relative_to(sessions)):
                return None, None, '等待采集就绪', 'not_ready'
            if latest != self.latest:
                self.latest = latest
                self.cache = {service_path: self.cache[service_path]}
            snapshot = self._read(latest.with_name(SNAPSHOT_NAME), latest.parent.resolve())
            return latest, snapshot, None, None
        except FileNotFoundError:
            return None, None, '等待 Buff 数据', 'missing'
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
            return None, None, 'Buff 数据暂不可用', 'invalid'

    def present_snapshot(self, loaded, *, now=None):
        latest, snapshot, message, reason = loaded
        if snapshot is not None:
            return self.view(snapshot, now=time.time() * 1000 if now is None else now, latest=latest)
        self.display_evidence = {'snapshot': reason}
        self.display_source = None
        self.section_statuses = (None, None)
        return message, {}

    def view(self, snapshot, *, now, latest=None):
        source = snapshot.get('source')
        stamp = snapshot.get('publishedAt')
        self.display_source = None
        self.section_statuses = (None, None)
        self.display_evidence = evidence = {'snapshot': 'invalid'}
        if (type(snapshot.get('schemaVersion')) is not int or snapshot['schemaVersion'] != 1
                or not isinstance(source, dict)
                or source.get('mode') != 'live' or not _id(source.get('sessionId'))
                or not _finite(stamp)):
            return 'Buff 数据暂不可用', {}
        self.display_source = (latest if latest is not None else self.latest, source['sessionId'], stamp)
        if not -MAX_FUTURE_MS <= now - stamp <= MAX_SNAPSHOT_AGE_MS:
            evidence['snapshot'] = 'stale'
            return 'Buff 数据暂不可用', {}
        if snapshot.get('status') not in ('observing', 'ambiguous'):
            evidence['snapshot'] = 'waiting'
            return '等待 Buff 数据', {}
        evidence['snapshot'] = 'fresh'
        boss_ids = self.selection.boss_watch_ids
        boss = snapshot.get('bossActor')
        boss = boss if _id(boss) else None
        watch_own = bool(self.selection.presets or self.selection.custom_ids)
        actor, own_status = None, None
        if watch_own:
            # actorNames is a player-candidate list, not a general NPC map.
            actor, evidence['own_identity'], own_status = self._resolve_own(snapshot)
        names = snapshot.get('actorNames')
        if boss is not None and isinstance(names, dict) and boss in names:
            boss = None  # A player cannot also be the Debuff target.
        rows = snapshot.get('buffs')
        if isinstance(rows, list) and len(rows) <= MAX_ROWS:
            evidence['seen_any'] = [row.get('buffNo') for row in rows if isinstance(row, dict)]
            if actor:
                evidence['seen_self'] = [row.get('buffNo') for row in rows
                                         if isinstance(row, dict) and row.get('actor') == actor]
        if not boss_ids:
            evidence['boss_target'] = 'not_watched'
        elif 'bossDebuffs' in snapshot:
            evidence['boss_target'] = 'identified' if boss else 'missing'
            rows = snapshot['bossDebuffs']
            if boss and isinstance(rows, list) and len(rows) <= MAX_BOSS_DEBUFFS:
                evidence['seen_boss'] = [row.get('buffNo') for row in rows
                                         if isinstance(row, dict) and row.get('actor') == boss]
        own_status, own = self._own_view(snapshot, now, actor) if actor else (own_status or '未选择 Buff', {})
        boss_status, debuffs = (self._boss_view(snapshot, now, boss_ids, boss)
                                if boss_ids else ('未选择 Buff', {}))
        self.section_statuses = (own_status, boss_status)
        if not watch_own and boss_ids:
            return boss_status, debuffs
        return ('实时观测' if own and debuffs else own_status), {**own, **debuffs}

    def _own_view(self, snapshot, now, actor):
        rows = snapshot.get('buffs')
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            return 'Buff 数据暂不可用', {}
        selected = {}
        for row in rows:
            if not isinstance(row, dict) or row.get('actor') != actor:
                continue
            slot, buff = row.get('slot'), row.get('buffNo')
            if not isinstance(slot, str) or type(buff) is not int:
                continue
            watched = (slot in self.selection.presets and PRESET_BY_ID.get(buff) == slot
                       or buff in self.selection.custom_ids and slot == custom_slot(buff))
            value = _active_display(row, now) if watched else None
            if value is None:
                continue
            if slot in selected:  # Malformed snapshots cannot choose between two states.
                return 'Buff 数据暂不可用', {}
            selected[slot] = value
            if slot == 'blood' and type(row.get('healingQualified')) is bool:
                value['healing_qualified'] = row['healingQualified']
            if slot == 'sishi' and row.get('estimated') is True:
                value['estimated'] = True
        return ('实时观测 · 仅本人' if selected else '暂无生效 Buff'), selected

    def _boss_view(self, snapshot, now, watch_ids, actor):
        if 'bossDebuffs' not in snapshot:
            return '等待 Boss 数据', {}  # Older display snapshots remain readable.
        if actor is None:
            return '等待识别 Boss', {}
        rows = snapshot['bossDebuffs']
        if not isinstance(rows, list) or len(rows) > MAX_BOSS_DEBUFFS:
            return 'Boss 数据暂不可用', {}
        selected = {}
        for row in rows:
            if not isinstance(row, dict) or row.get('actor') != actor:
                continue
            buff = row.get('buffNo')
            value = (_active_display(row, now) if type(buff) is int
                     and buff in watch_ids else None)
            if value is None:
                continue
            slot = boss_slot(buff)
            if slot in selected:
                return 'Boss 数据暂不可用', {}
            selected[slot] = {**value, 'provider': _provider_name(row.get('providerName'))}
        return ('实时观测 · Boss' if selected else '暂无生效 Debuff'), selected
