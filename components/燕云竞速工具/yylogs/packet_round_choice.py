"""Small, bounded local files for choosing what enters the battle history."""
from pathlib import Path
import re

from yylogs.manual_recording import atomic_json, read_json

PREFERENCE = 'packet_round_preferences.json'
COMMAND = 'packet_round_command.json'
PENDING = 'packet_pending_round.json'


def choice_json(path, root):
    path, root = Path(path), Path(root).resolve()
    if (path.is_symlink() or path.is_junction() or path.resolve().parent != root):
        raise ValueError('战斗保存设置路径无效')
    value = read_json(path)
    return value if isinstance(value, dict) else {}


def round_preferences(logs):
    try:
        return choice_json(Path(logs) / PREFERENCE, logs)
    except (OSError, ValueError, TypeError):
        return {}


def update_round_preference(logs, name, enabled):
    logs = Path(logs)
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / PREFERENCE
    values = choice_json(path, logs)
    values[name] = bool(enabled)
    values.pop('clear_on_scene_change', None)
    values.pop('clear_on_scene_change_since_ms', None)
    atomic_json(path, values)


def round_key(value):
    if (isinstance(value, (tuple, list)) and len(value) == 3
            and all(isinstance(part, str) and 0 < len(part) <= 4096 for part in value)):
        return tuple(value)
    return None


def deferred_round(logs):
    """Read only the latest deferred session, never scan old recordings."""
    try:
        session = choice_json(Path(logs) / PENDING, logs).get('session')
        if not isinstance(session, str) or not re.fullmatch(r'\d{8}_\d{6}_packet_[0-9a-f]{8}', session):
            return None
        base = (Path(logs) / 'manual_captures').resolve()
        folder = base / session
        if folder.resolve() != folder or folder.is_symlink() or folder.is_junction():
            return None
        result = choice_json(folder / 'packet_capture_result.json', folder)
        choice = result.get('deferred_round_choice')
        if (result.get('schema') == 'yylogs.packet-result/1' and result.get('backend') == 'packet'
                and result.get('cleanup_verified') is True and result.get('manual_round_selection') is True
                and isinstance(choice, dict) and round_key(choice.get('key'))):
            return folder, choice
    except (OSError, ValueError, TypeError):
        pass
    return None


def deferred_action(folder, choice, action, token):
    """Handle a stopped worker's exact round without querying the game."""
    from yylogs.packet_records import import_packet_battle, read_json as read_battle, timestamp
    from yylogs.packet_limits import MAX_BATTLE_MS
    folder = Path(folder).resolve()
    result_path = folder / 'packet_capture_result.json'
    result = choice_json(result_path, folder)
    key = round_key(choice.get('key'))
    battle_id = choice.get('battle')
    if (result.get('schema') != 'yylogs.packet-result/1' or result.get('backend') != 'packet'
            or result.get('cleanup_verified') is not True or result.get('manual_round_selection') is not True
            or result.get('deferred_round_choice') != choice or key is None
            or action not in ('save', 'discard') or not isinstance(battle_id, str)
            or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', battle_id)):
        raise ValueError('待处理的战斗已变更，请重新确认')
    capture = Path(key[0]).parent
    relative = capture.relative_to(folder / 'packet/sessions')
    path = capture / 'battles' / battle_id / 'battle.json'
    if (len(relative.parts) != 2 or capture.name != 'capture' or Path(key[0]).name != 'latest.json'
            or any(item.is_symlink() or item.is_junction() or item.resolve() != item
                   for item in (capture, path.parent, path))):
        raise ValueError('本场存档路径无效')
    ids = [value for value in result.get('record_ids', []) if isinstance(value, str)
           and re.fullmatch(r'battle_[a-f0-9]{24}', value)]
    store = folder.parents[1] / 'yylogs_imported/battles'
    if action == 'save':
        if path.is_file():
            battle = read_battle(path)
            clock = battle['clock']
            if clock.get('endReason') == 'capture-stopped':
                from yylogs.packet_battle_logs import is_sealed_capture_interruption
                if not is_sealed_capture_interruption(battle, choice_json(capture / 'completion.json', capture)):
                    raise ValueError('待处理的战斗边界已变更')
            if ((battle['id'], battle['source']['sessionId'], clock['startObservedAt']) != (battle_id, *key[1:])
                    or battle.get('status') not in ('ended','interrupted')
                    or not isinstance(clock.get('endObservedAt'), str)
                    or not 0 < timestamp(clock['endObservedAt']) - timestamp(key[2]) <= MAX_BATTLE_MS):
                raise ValueError('待处理的战斗边界已变更')
            record_id = import_packet_battle(path, store, keep_unsealed_source=True,
                                             expected=(key[1], battle_id, key[2]))
        else:
            # An earlier publication may have succeeded before its session
            # result could be updated; retry only this exact verified receipt.
            from yylogs.battle_records import load_record
            receipt = choice_json(path.with_name('record-link.json'), path.parent)
            record_id = receipt.get('record_id', '')
            if (receipt.get('schema') != 'yylogs.battle-log-receipt/1'
                    or receipt.get('battle') != battle_id
                    or not re.fullmatch(r'battle_[a-f0-9]{24}', record_id)):
                raise ValueError('未找到本场战斗的原始数据')
            snapshot = load_record(store / record_id)['buff_timeline']['packet_snapshot']
            if (snapshot['battle_id'], snapshot['session'], snapshot['start']) != (battle_id, *key[1:]):
                raise ValueError('已保存记录与本场不匹配')
        if record_id not in ids:
            ids.append(record_id)
        atomic_json(folder / 'packet_records.json', {'record_ids':ids})
    else:
        result['discarded_round_keys'] = [*result.get('discarded_round_keys', [])[-31:], list(key)]
    result.update(record_ids=ids, deferred_round_choice=None, round_choice_ack=token,
                  deferred_round_notice='本场已保存' if action == 'save' else '本场已清除')
    atomic_json(result_path, result)
    return result
