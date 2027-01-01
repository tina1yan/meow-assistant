"""Project observed names and narrow local-role evidence from decoded packets."""
from collections import OrderedDict

from p1_encounter_identity import actor_hash, scalar
from property_preset import get_preset

DUNGEON_STATISTIC = 779606888  # rpc_dungeon_show_statistic
MAX_REMOVALS = 5000


class IdentityStream:
    def __init__(self):
        # Preserve the existing hit-receiver bindings independently of the
        # stricter, scene-scoped name/role lookup.
        self.guids = {}
        self.scoped_guids = {}
        self.classes = {}
        self.names = OrderedDict()
        self.global_avatar = None
        self.binding_change = None
        self.guid_nickname = None
        self.preset = get_preset()

    def forget_names(self, actor):
        self.names.pop(actor, None)

    def statistic_recipient(self, parent, item, message):
        # Only the observed client-recipient envelope, not a direct/filtered
        # method call, a progress counter, or a generic property/receiver ID.
        if (parent.DESCRIPTOR.name != 'AoiProp' or item.oper != 54
                or len(item.ListFields()) != 2 or not parent.guid or message.guid != parent.guid
                or not message.method.HasField('index') or not message.HasField('smsgpack')
                or message.method.index != DUNGEON_STATISTIC
                or len(message.method.ListFields()) != 1 or len(message.ListFields()) != 4
                or not message.id or len(message.id) > 128 or not message.smsgpack):
            return None
        actor = actor_hash(message.id)
        if (self.scoped_guids.get(parent.guid, actor) != actor
                or self.classes.get(actor, b'PlayerAvatar') not in (b'PlayerAvatar', b'Avatar')):
            return None
        # The caller must still validate the decoded statistics and check that
        # the recipient belongs to its roster. This key never selects a Buff.
        return {'actor': actor, 'guid': str(parent.guid)}

    def consume(self, msg):
        typ = msg.DESCRIPTOR.name
        self.binding_change = None
        self.guid_nickname = None
        if typ == 'AoiGuid':
            for guid in msg.leave:
                self.guids.pop(guid, None)
                if self.global_avatar is None or guid != self.global_avatar[0]:
                    self.scoped_guids.pop(guid, None)
            for guid in msg.remove:
                self.guids.pop(guid, None)
                actor = self.scoped_guids.pop(guid, None)
                if actor:
                    self.forget_names(actor)
                if self.global_avatar and guid == self.global_avatar[0]:
                    self.global_avatar = None
            if msg.remove:
                # A rotating AOI binding is not itself logout. Explicit
                # removal of the global avatar is a role boundary.
                self.binding_change = ({'kind': 'remove', 'guids': [str(g) for g in msg.remove]}
                                       if len(msg.remove) <= MAX_REMOVALS else {'kind': 'reset'})
            return []
        if typ == 'SpaceData' and msg.HasField('dict'):
            # The global avatar is login-scoped. Nearby entity bindings are
            # scene-scoped; don't attach a new scene's properties to old GUIDs.
            self.scoped_guids.clear()
            self.classes.clear()
            if self.global_avatar:
                guid, actor = self.global_avatar
                self.scoped_guids[guid] = actor
                self.classes[actor] = b'PlayerAvatar'
            return []
        if typ == 'AreaCreateEntityMsg':
            self.guids.pop(msg.guid, None)
            previous = self.scoped_guids.pop(msg.guid, None)
            actor = actor_hash(msg.id) if msg.id else None
            if previous and previous != actor:
                self.forget_names(previous)
            if actor:
                self.guids[msg.guid] = actor
                self.scoped_guids[msg.guid] = actor
                self.classes[actor] = msg.name
            login = (actor is not None and msg.guid > 0 and msg.name == b'PlayerAvatar'
                     and msg.type == 1  # CT_GLOBAL, not another visible avatar
                     and (not msg.HasField('props') or msg.props.guid == msg.guid))
            if self.global_avatar and (login or (self.global_avatar[0] == msg.guid and
                                                 (self.global_avatar[1] != actor or msg.name != b'PlayerAvatar'))):
                old_guid, old_actor = self.global_avatar
                if old_guid != msg.guid:
                    self.scoped_guids.pop(old_guid, None)
                if old_actor != actor:
                    self.forget_names(old_actor)
                self.global_avatar = None
            if login:
                self.global_avatar = (msg.guid, actor)
                self.forget_names(actor)  # The explicit login may reassert a name.
            if msg.guid > 0:
                human = msg.name in (b'PlayerAvatar', b'Avatar')
                self.binding_change = {'kind': 'login-avatar' if login else 'entity-bind',
                                       'actor': actor if human else None, 'guid': str(msg.guid)}
        out = []
        unresolved = set()

        def read_name(value):
            if not isinstance(value, bytes) or len(value) > 256:
                return
            try:
                name = value.decode('utf8')
            except UnicodeDecodeError:
                return
            if not name.strip() or len(name) > 160 or any(ord(x) < 32 or ord(x) == 127 for x in name):
                return
            return name

        def remember(raw_id, value, source, evidence):
            if not raw_id or (name := read_name(value)) is None:
                return
            actor = raw_id if isinstance(raw_id, str) else actor_hash(raw_id)
            seen = self.names.setdefault(actor, {})
            self.names.move_to_end(actor)
            if len(self.names) > MAX_REMOVALS:
                self.names.popitem(last=False)
            if seen.get(source) == name:
                return
            seen[source] = name
            out.append({'idHash': actor, 'name': name, 'nameSource': source,
                        'identityEvidence': {'preset': self.preset.id, 'message': typ, **evidence}})

        def walk(m, path=(), actor=None, explicit_eid=False, depth=0, nickname_scope=True):
            if depth > 30:
                raise ValueError('Identity property nesting exceeds limit')
            fields = m.DESCRIPTOR.fields_by_name
            if 'guid' in fields and m.HasField('guid'):
                actor = self.scoped_guids.get(m.guid)
            if m.DESCRIPTOR.name == 'PropItem':
                if m.eid:
                    actor = actor_hash(m.eid)
                    explicit_eid = True
                if m.path:
                    path = tuple(self.preset.key(v) for v in m.path)
                if m.HasField('name'):
                    path += (self.preset.key(m.name),)
                if m.HasField('value'):
                    value = scalar(m.value)
                    if (path == ('base', 'nickname') and actor
                            and typ in ('AreaCreateEntityMsg', 'AoiProp')
                            and self.classes.get(actor, b'Avatar') in (b'Avatar', b'PlayerAvatar')):
                        remember(actor, value, 'wire.avatar.base.nickname', {
                            'propertyIndexes': [self.preset.indexes[n] for n in ('base', 'nickname')],
                            'actorIdBasis': 'property.eid' if explicit_eid else 'avatar.guid'})
                    if (path == ('base', 'nickname') and typ == 'AoiProp' and nickname_scope and actor is None
                            and not explicit_eid and msg.guid > 0 and m.oper != 4
                            and (name := read_name(value)) is not None and len(unresolved) < 2):
                        unresolved.add(name)
                    if (len(path) == 4 and path[:2] in (('team', 'players_base'), ('loading_data', 'player_data'))
                            and isinstance(path[2], bytes) and path[3] == 'nickname'):
                        scope = '.'.join(path[:2])
                        remember(path[2], value, f'wire.{scope}.nickname', {
                            'path': f'{scope}.[actorId].nickname', 'actorIdFromDictionaryKey': True})
                    if (len(path) == 5 and path[0] in ('combat_stat', 'combat_stat_data')
                            and path[2] in ('combat_stat_detail', 'own_skill_detail', 'own_combat_stat_detail',
                                            'last_combat_stat_detail', 'total_combat_stat_detail')
                            and isinstance(path[3], bytes) and path[4] == 'name'):
                        remember(path[3], value, 'wire.combat_stat_detail.name', {
                            'path': path[0]+'.*.'+path[2]+'.[actorId].name', 'actorIdFromDictionaryKey': True})
            for f, v in m.ListFields():
                if f.type == f.TYPE_MESSAGE:
                    for child in (v if f.is_repeated else [v]):
                        walk(child, path, actor, explicit_eid, depth + 1,
                             nickname_scope and f.name in ('props', 'dict', 'item'))
        walk(msg)
        if len(unresolved) == 1:
            self.guid_nickname = {'guid': str(msg.guid), 'name': unresolved.pop(), 'preset': self.preset.id}
        return out
