"""Infer styles from numeric observed martial membership and user-defined pairs."""
from functools import lru_cache
import json
from pathlib import Path
from decimal import Decimal
import math

from yylogs.rules_store import read_rule_json, register_cache_clearer

@lru_cache(maxsize=1)
def catalog():
    return read_rule_json('yylogs', 'martial_styles.json',
                          Path(__file__).parent / 'resources/martial_styles.json')

register_cache_clearer(catalog.cache_clear)

def skill_id(value):
    if type(value) is int and 0 < value <= 2**53-1:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 16:
        number = int(value)
        return number if 0 < number <= 2**53-1 else None
    return None

def infer_style_ids(ids, *, truncated=False):
    data = catalog()
    arts = set()
    for raw in ids:
        key = skill_id(raw)
        entry = data['skills'].get(str(key))
        if entry:
            arts.add(entry['martial_id'])
    styles = [name for name, pair in data['rules'].items() if set(pair) <= arts]
    # Prefer one complete user-defined pair even when another martial art is observed.
    if truncated:
        name = '待判定'
    elif len(styles) == 1:
        name = styles[0]
    elif len(arts) >= 2:
        name = '混搭'
    else:
        name = '待判定'
    # One observed weapon is evidence for a candidate, never a confirmed pair.
    candidates = [s for s,pair in data['rules'].items() if arts.intersection(pair)] if len(arts)==1 else []
    candidate = candidates[0] if len(candidates)==1 and not truncated else ''
    return {'name': name, 'candidate':candidate, 'styles': styles, 'martial_ids': sorted(arts),
            'evidence': [data['martial_names'][str(k)] for k in sorted(arts)],
            'truncated': bool(truncated), 'basis': 'observed_martial_ids'}

def infer_style(skill_rows):
    ids = set()
    for row in skill_rows or ():
        amount = row.get('damage', row.get('healing', 0))
        if isinstance(amount, bool) or not isinstance(amount, (int, float, Decimal)) or not math.isfinite(amount) or amount <= 0:
            continue
        raw = row.get('raw_skill_ids', [])
        if isinstance(raw, list):
            ids.update(key for value in raw if (key := skill_id(value)) is not None)
        key = skill_id(row.get('skill_id'))
        if key is not None:
            ids.add(key)
    return infer_style_ids(ids)

def style_caption(observation):
    candidate=observation.get('candidate')
    return candidate+'·推' if candidate else observation.get('name') or '待判定'

def style_tooltip(observation):
    text = '本场武学  ' + ('、'.join(observation.get('evidence', [])) or '暂无可识别的技能')
    if observation.get('truncated'):
        text += '\n观察记录已达上限，暂不确认流派。'
    elif observation.get('candidate'):
        text += '\n只看到一门武学，推测为「'+observation['candidate']+'」。另一门武学尚未确认。'
    elif observation.get('name')=='混搭':
        text += '\n没有唯一匹配的武学组合。'
    elif len(observation.get('styles',()))==1:
        text += '\n已观察到该流派的两门武学。'
    if observation.get('retained'):
        text += '\n当前统计缺少该队员的武学，沿用本场已确认的记录。'
    return text

def annotate_members(members, details, usage=None):
    for member in members:
        observation = (infer_style_ids(usage.get(member.get('id'), ())) if usage is not None
                       else infer_style(details.get(member.get('id'), {}).get('rows', [])))
        member['style_observation'] = observation
        member['style'] = style_caption(observation)

def party_labels(members, names, owner=None, *, live=False):
    """Resolve by same-encounter actor, never by row, damage rank or another party."""
    from yylogs.actor_names import valid_name
    # Scope ordinal is independent of sorting, and consistent with history.
    ordinal={actor:i for i,actor in enumerate(sorted(row['id'] for row in members),1)}
    result=[]
    for row in members:
        actor=row['id']
        raw=names.get(actor)
        mine=actor==owner or row.get('local') is True
        if valid_name(raw):
            name=raw.strip()
            source='nickname'
        elif mine:
            name='本人'
            source='self'
        else:
            obs=row.get('style_observation') or {}
            arts=obs.get('evidence') or ()
            if len(arts)==1:
                title=arts[0]
            elif len(arts)>=2 and len(obs.get('styles',()))==1:
                title=obs['styles'][0]+'流派'
            elif len(arts)>=2:
                title='混搭'
            else:
                title='未署名'
            n=ordinal[actor]
            name=title+' '+(chr(0x245f+n) if n<=20 else str(n))
            source='martial' if arts else 'unknown'
        if live and mine and source=='nickname':name+=' · 本人'
        row.update(name=name,name_source=source)
        result.append(row)
    return result

def identity_note(member):
    return {'martial':'本场没有昵称，按观察到的武学标记。序号只用于区分本场队员。',
            'unknown':'本场没有昵称，也没有足够的武学记录。序号只用于区分本场队员。',
            'self':'本场已确认本人，未收到昵称。'}.get(member.get('name_source'),'')

def snapshot_styles(snapshot, session, clock):
    """Invalid optional evidence cannot invalidate the damage meter."""
    summary = snapshot.get('partySkills')
    if not isinstance(summary, dict) or (summary.get('sessionId'), summary.get('startObservedAt'), summary.get('spaceHash')) != (session, clock.get('startObservedAt'), clock.get('spaceHash')):
        return {}
    rows = summary.get('actors')
    if not isinstance(rows, list) or len(rows) > 128:
        return {}
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            return {}
        actor, ids = row.get('idHash'), row.get('skillIds')
        if not isinstance(actor, str) or not 0 < len(actor) <= 160 or actor in result or not isinstance(ids, list) or len(ids) > 96 or any(type(key) is not int or skill_id(key) is None for key in ids):
            return {}
        result[actor] = infer_style_ids(ids, truncated=bool(summary.get('truncated') or row.get('truncated')))
    return result
