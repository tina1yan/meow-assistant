"""Per-encounter NPC views; selection never rewrites captured evidence."""
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import json
import sys
from yylogs.rules_store import read_rule_json, register_cache_clearer


@lru_cache(maxsize=1)
def _template_names():
    from yylogs.runtime_scope import dungeon_catalog
    boss_names = defaultdict(set)
    for dungeon in dungeon_catalog().values():
        for boss in dungeon.get('boss_names', []):
            if type(boss.get('boss_no')) is int and boss.get('name'):
                boss_names[boss['boss_no']].add(boss['name'])
    catalog = read_rule_json(
        'yylogs', 'entity_names.json',
        Path(__file__).parent / 'resources/entity_names.json')
    if catalog.get('language') != 'zh_cn':
        raise ValueError('invalid entity name catalog')
    schema = catalog.get('schema')
    if schema == 'yylogs.entity-name-catalog/2':
        rows = catalog.get('names')
        if not isinstance(rows, dict):
            raise ValueError('invalid entity name catalog')
        entries = []
        for template, name in rows.items():
            if isinstance(template, str) and template.isdecimal():
                entries.append((int(template), name))
            else:
                raise ValueError('invalid entity name template')
    elif schema == 'yylogs.entity-name-catalog/1':
        entries = [(row.get('template_no'), row.get('name')) for row in catalog.get('entries', [])
                   if isinstance(row, dict) and row.get('basis') and row.get('evidence')]
    else:
        raise ValueError('invalid entity name catalog')
    names = {}
    for template, name in entries:
        if type(template) is not int or template <= 0 or not isinstance(name, str) or not name.strip():
            raise ValueError('invalid entity name entry')
        names[template] = name.strip()
    # Dungeon metadata is the reviewed identity for a Boss template. Use the
    # broad ordinary-entity catalog as the fallback for every other entity.
    resolved_bosses = {template: next(iter(values)) for template, values in boss_names.items()
                       if len(values) == 1}
    return {**names, **resolved_bosses}


@lru_cache(maxsize=1)
def _boss_group_meta():
    """Return reviewed dual-bar group roles keyed by NPC template."""
    roots = []
    if getattr(sys, "frozen", False):
        # One-file builds execute from a temporary extraction directory. The
        # reviewed runtime config remains beside the installed executable.
        roots.append(Path(sys.executable).resolve().parent)
        roots.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)))
    roots.append(Path(__file__).resolve().parents[1])
    paths = []
    for root in roots:
        path = root / "yylogs/resources/boss-entities.json"
        if path not in paths:
            paths.append(path)
    try:
        bundled = next((path for path in paths if path.is_file()), paths[-1])
        catalog = read_rule_json('runtime', 'boss-entities.json', bundled)
        entities = catalog.get("entities") or {}
        groups = catalog.get("groups") or {}
        result = {}
        for template, meta in entities.items():
            if not isinstance(meta, dict) or not meta.get("group"):
                continue
            group, role = meta["group"], meta.get("role")
            if (not str(template).isdecimal() or int(template) <= 0
                    or group not in groups or role not in ("body", "soul")):
                continue
            result[int(template)] = {"group": group, "role": role}
        return result
    except (OSError, StopIteration, ValueError, TypeError):
        return {}


def _pair_group_health(entities):
    """Attach the paired soul HP curve as a body entity's second HUD bar."""
    metadata = _boss_group_meta()
    enriched = []
    for entity in entities:
        pair = metadata.get(entity.get("template_no"))
        # A missing or outdated pairing rule must never replace evidence that
        # was already present in the saved entity. Frozen builds can run from
        # a different directory than the source/runtime tree.
        virtual_hp = list(entity.get("virtual_hp") or [])
        if pair and pair["role"] == "body":
            companions = [
                other for other in entities
                if other.get("id") != entity.get("id")
                and (meta := metadata.get(other.get("template_no")))
                and meta["group"] == pair["group"] and meta["role"] == "soul"
            ]
            if len(companions) == 1:
                source = companions[0].get("hp") or []
                if any(not row.get("gap") for row in source):
                    virtual_hp = [dict(row) for row in source]
        enriched.append({**entity, "virtual_hp": virtual_hp})
    return enriched


def pair_boss_health_entities(snapshot):
    """Repair derived dual-bar curves without changing stored real observations."""
    entities = _pair_group_health(list(snapshot.get("entities") or []))
    result = {**snapshot, "entities": entities}
    selected = set(snapshot.get("boss_ids") or [])
    chosen = [entity for entity in entities if entity.get("id") in selected]
    if len(chosen) == 1:
        result["virtual_hp"] = chosen[0].get("virtual_hp", [])
    return result


def entity_observations(context, events, lower, upper, start, names, *, terminal=lambda row: False):
    from yylogs.packet_records import _identity, number, timestamp, _boss_qi_rows
    metadata, grouped = {}, defaultdict(list)
    seeds, health = {}, defaultdict(list)

    def identify(row):
        actor = row.get('actorHash')
        if _identity(actor) and row.get('entityClass') == 'Npc':
            previous = metadata.get(actor, {})
            template = row.get('npcTemplateNo')
            metadata[actor] = {'id': actor, 'template_no': template
                               if type(template) is int and template > 0 else previous.get('template_no'),
                               'name': names.get(actor) or previous.get('name')}

    for row in context.get('npcs') or []:
        identify(row)
    for row in events:
        when = timestamp(row['observedAt'])
        if when > upper:
            break
        if when == upper and not terminal(row):
            continue
        kind = row.get('kind')
        if kind == 'encounter-identity' and when >= lower:
            for npc in row.get('npcs') or []:
                identify(npc)
        actor = row.get('actorHash') if kind == 'npc-health' else row.get('targetActorHash')
        if kind not in ('npc-health', 'target-qi-state') or not _identity(actor):
            continue
        grouped[actor].append(row)
        if kind != 'npc-health':
            continue
        if when >= lower or actor in metadata:
            identify({**row, 'entityClass': 'Npc'})
        hp, maximum = row.get('currentHp'), row.get('maxHp')
        valid = (row.get('available') is True and number(hp) and number(maximum)
                 and maximum > 0 and hp <= maximum)
        sample = {'timestamp': row['observedAt'], 'hp': hp if valid else None,
                  'hp_max': maximum if valid else None, 'gap': not valid, 'state': True}
        if when < lower:
            seeds[actor] = sample
        else:
            health[actor].append(sample)
    output = []
    for actor, meta in metadata.items():
        hp = health[actor]
        if actor in seeds and not seeds[actor]['gap']:
            hp.insert(0, {**seeds[actor], 'timestamp': start})
        output.append({**meta, 'hp': hp, 'virtual_hp': [],
                       'qi': _boss_qi_rows(grouped[actor], {actor}, lower, upper)})
    return _pair_group_health(output)


def entity_options(snapshot, *, infer=True):
    from yylogs.runtime_scope import dungeon_catalog
    configured = dungeon_catalog().get(str(snapshot.get('dungeon_sid')), {}).get('boss_names', [])
    expected = [boss for boss in configured if boss.get('boss_id') == snapshot.get('npc_no')] or configured
    boss_names = {boss['name'] for boss in expected if boss.get('name')}
    boss_templates = {boss['boss_no'] for boss in expected if type(boss.get('boss_no')) is int}
    ranked = []
    verified = set(snapshot.get('boss_candidate_ids', []))
    inferred = primary_buff_target(snapshot) if infer and not verified else None
    entities = list(snapshot.get('entities', []))
    group_meta = _boss_group_meta()
    group_rows = defaultdict(lambda: {"body": [], "soul": []})
    for entity in entities:
        pair = group_meta.get(entity.get('template_no'))
        if pair:
            group_rows[pair['group']][pair['role']].append(entity['id'])
    paired_souls = {
        soul
        for roles in group_rows.values() if roles["body"] and len(roles["soul"]) == 1
        for soul in roles["soul"]
    }
    entities = [entity for entity in entities if entity['id'] not in paired_souls]
    if inferred and not any(entity['id'] == inferred for entity in entities):
        entities.append({'id': inferred, 'hp': [], 'virtual_hp': [], 'qi': []})
    template_names = None
    for entity in entities:
        name = entity.get('name')
        template = entity.get('template_no')
        if not name and type(template) is int:
            if template_names is None:
                template_names = _template_names()
            name = template_names.get(template)
        named_boss = (entity.get('template_no') in boss_templates
                      or bool(name and name in boss_names))
        is_inferred = entity['id'] == inferred and not named_boss
        if is_inferred:
            from yylogs.dungeon_identity import resolve_dungeon_identity
            identity = resolve_dungeon_identity(snapshot.get('dungeon_sid'), boss_group_id=snapshot.get('npc_no'))
            name = f"{identity['boss_name'] or '主要交战目标'}（推定目标）"
        option = {'id': entity['id'], 'name': name, 'is_boss': named_boss, 'is_inferred': is_inferred,
                  'template_no': entity.get('template_no'),
                  'hp_count': sum(not row.get('gap') for row in entity['hp']),
                  'virtual_hp_count': sum(not row.get('gap') for row in entity.get('virtual_hp', [])),
                  'qi_count': sum(not row.get('gap') for row in entity['qi'])}
        ranked.append((0 if named_boss else 1 if entity['id'] in verified else 2 if is_inferred else 3, option))
    return [option for _, option in sorted(
        ranked, key=lambda item: (item[0],
                                  -(item[1]['hp_count'] + item[1]['qi_count']),
                                  -item[1]['hp_count'], -item[1]['qi_count'], item[1]['id']))]


def primary_buff_target(snapshot):
    """Find the party's dominant Debuff recipient for display only."""
    from yylogs.damage_kinds import event_kind
    from yylogs.dungeon_identity import resolve_dungeon_identity
    if not snapshot.get('buffs') or not snapshot.get('hits') or not snapshot.get('npc_no'):
        return None
    if not resolve_dungeon_identity(snapshot.get('dungeon_sid'), boss_group_id=snapshot['npc_no'])['boss_name']:
        return None
    roster = {row['id'] for row in snapshot.get('actors', [])}
    damage, counts = Counter(), Counter()
    for hit in snapshot['hits']:
        actor, target = hit['source'], hit.get('target')
        if (actor in roster and target and target not in roster and hit['amount'] > 0
                and event_kind({'calcpoint_id': hit.get('calcpoint')})[0] == 'damage'):
            damage[target] += hit['amount']
            counts[target] += 1
    leading = damage.most_common(2)
    if not leading:
        return None
    actor, amount = leading[0]
    if counts[actor] < 3 or amount * 2 <= damage.total() or (len(leading) > 1 and amount < 2 * leading[1][1]):
        return None
    if any(row.get('targetActorHash') == actor and row.get('sourceActorHash') in roster
           and row.get('kind') in ('apply_candidate', 'update', 'snapshot') for row in snapshot['buffs']):
        return actor


def select_entity(snapshot, actor=None, *, options=None, infer=True):
    if options is None:
        options = entity_options(snapshot, infer=infer)
    if not options:
        return snapshot
    if actor is None:
        actor = options[0]['id']
    selected = next((row for row in snapshot['entities'] if row['id'] == actor), None)
    if selected is None and any(row['id'] == actor for row in options):
        # A wire hit/Buff target can be visible without its AOI resource entity.
        selected = {'hp': [], 'virtual_hp': [], 'qi': []}
    if selected is None:
        raise ValueError('请选择本场采集到的实体')
    return {**snapshot, 'boss_ids': [actor], 'hp': selected['hp'],
            'virtual_hp': selected.get('virtual_hp', []), 'qi': selected['qi']}


def preferred_entity(record):
    from yylogs.observation_preferences import preferences
    choices = preferences(record).get('boss_entity_by_record', {})
    return choices.get(record.get('source_sha256')) if isinstance(choices, dict) else None


def remember_entity(record, actor):
    from yylogs.observation_preferences import preferences, save_preference
    if actor is not None and actor not in {row['id'] for row in record.get('boss_entity_options', [])}:
        raise ValueError('请选择本场采集到的实体')
    previous = preferences(record).get('boss_entity_by_record', {})
    choices = dict(previous) if isinstance(previous, dict) else {}
    choices[record['source_sha256']] = actor
    save_preference(record, 'boss_entity_by_record', choices)


def _clear_rule_caches():
    _template_names.cache_clear()
    _boss_group_meta.cache_clear()


register_cache_clearer(_clear_rule_caches)
