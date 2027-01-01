"""Opt-in observations of candidate resource 30, not a HUD value decoder."""
from itertools import islice
import json
import math
import re
import sys

from p1_encounter_identity import actor_hash


MAX_BYTES = 256 * 1024
MAX_OBSERVATIONS = 32
STATISTIC_BASIS = 'dungeon-statistic-recipient'
CAPPED = b'{"kind":"capture-limit"}\n'
PACKET_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z')
CANDIDATES = {
    ('attr', container, key): (container, label)
    for container in ('own_dynamic_attr', 'dynamic_attr')
    for key, label in (('30', 'current-candidate'), ('30_MAX', 'maximum-candidate'))
}
CANDIDATES[('attr', 'resource_id_map', '30')] = ('resource_id_map', 'mapping-candidate')


def observations(items, preset, actor, parent=()):
    def key(value):
        decoded = preset.key(value)
        if decoded == b'30' or type(decoded) is int and decoded == 30:
            return '30'
        return '30_MAX' if decoded == b'30_MAX' else decoded

    for item in items:
        if item.HasField('eid') and actor_hash(item.eid) != actor:
            continue
        path = tuple(map(key, item.path)) if item.path else parent
        if item.HasField('name'):
            path += (key(item.name),)
        if path in CANDIDATES:
            container, field = CANDIDATES[path]
            row = {'container': container, 'field': field, 'operation': item.oper}
            if item.oper != 4 and item.HasField('value'):
                fields = item.value.ListFields()
                if len(fields) == 1:
                    descriptor, number = fields[0]
                    if descriptor.name in ('ivalue', 'fvalue', 'dvalue') and math.isfinite(number):
                        row.update(value=number, encoding=descriptor.name)
            yield row
        if item.HasField('dict') and item.oper != 4:
            yield from observations(item.dict.item, preset, actor, path)


class FanhuaDiagnostic:
    def __init__(self, path, identity):
        self.identity = identity
        self.avatar = None
        self.avatar_basis = None
        self.recipient = None
        self.size = 0
        self.stream = open(path, 'xb', buffering=0)
        try:
            self.write({'kind': 'diagnostic-start', 'schema': 1, 'candidateKey': '30',
                        'preset': identity.preset.id, 'identityBasis': 'global-player-avatar',
                        'fallbackIdentityBasis': STATISTIC_BASIS,
                        'timestampBasis': 'packet-reception'})
        except Exception:
            self.stream.close()
            raise

    def write(self, row):
        data = (json.dumps(row, separators=(',', ':'), allow_nan=False) + '\n').encode('ascii')
        if self.size + len(data) + len(CAPPED) > MAX_BYTES:
            self.stream.write(CAPPED)
            self.stream.close()
            return
        self.stream.write(data)
        self.size += len(data)

    def confirm_recipient(self, verdict):
        if self.stream.closed or self.recipient is None or not isinstance(verdict, dict):
            return
        avatar, first, last, _ = self.recipient
        number = verdict.get('decoderJob')
        if (type(number) is int and first <= number <= last
                and verdict.get('guid') == str(avatar[0]) and verdict.get('actor') == avatar[1]):
            self.recipient = (avatar, first, last, True)

    def scoped_recipient(self, msg, job, statistics, scene_reset):
        kind = msg.DESCRIPTOR.name
        if self.identity.global_avatar or scene_reset:
            self.recipient = None
            return None
        if self.recipient:
            (guid, actor), *_ = self.recipient
            if ((kind == 'AoiGuid' and (guid in msg.leave or guid in msg.remove))
                    or (kind == 'AreaCreateEntityMsg' and msg.guid == guid
                        and (self.identity.scoped_guids.get(guid) != actor
                             or msg.name not in (b'Avatar', b'PlayerAvatar')))):
                self.recipient = None

        # The Python worker can be ahead of the statistic validator. A verdict
        # only applies after it arrives and only within the same observed scope.
        candidates = {(msg.guid, row['localRecipient']['actor']) for row in statistics
                      if 'localRecipient' in row}
        number = job.get('id')
        if len(candidates) > 1:
            self.recipient = None
        elif candidates and type(number) is int:
            candidate = candidates.pop()
            if self.recipient and self.recipient[0] == candidate:
                _, first, _, confirmed = self.recipient
                self.recipient = (candidate, first, number, confirmed)
            else:
                self.recipient = (candidate, number, number, False)
        return self.recipient[0] if self.recipient and self.recipient[3] else None

    def consume(self, msg, job, statistics=()):
        if self.stream.closed:
            return
        try:
            self.observe(msg, job, statistics)
        except Exception:
            self.stream.close()
            print('Fanhua diagnostic stopped; decoder unaffected.', file=sys.stderr, flush=True)

    def observe(self, msg, job, statistics):
        kind = msg.DESCRIPTOR.name
        avatar = self.identity.global_avatar
        if avatar and self.identity.scoped_guids.get(avatar[0]) != avatar[1]:
            avatar = None
        scene_reset = kind == 'SpaceData' and msg.HasField('dict')
        recipient = self.scoped_recipient(msg, job, statistics, scene_reset)
        basis = 'global-player-avatar' if avatar else STATISTIC_BASIS if recipient else None
        avatar = avatar or recipient
        initial = kind == 'AreaCreateEntityMsg' and (self.identity.binding_change or {}).get('kind') == 'login-avatar'
        changed = initial or (avatar, basis) != (self.avatar, self.avatar_basis)
        boundary = ('avatar-bound' if avatar else 'avatar-lost') if changed else None
        if not boundary and scene_reset:
            boundary = 'scene-reset'
        self.avatar, self.avatar_basis = avatar, basis

        items = ()
        if avatar and initial and msg.HasField('props'):
            items = msg.props.props
        elif avatar and kind == 'AoiProp' and msg.guid == avatar[0]:
            items = msg.props
        rows = list(islice(observations(items, self.identity.preset, avatar[1]), MAX_OBSERVATIONS + 1)) if items else []
        if not rows and not boundary:
            return
        row = {'kind': 'observation', 'message': kind, 'observations': rows[:MAX_OBSERVATIONS]}
        if boundary:
            row['boundary'] = boundary
        if basis:
            row['identityBasis'] = basis
        if len(rows) > MAX_OBSERVATIONS:
            row['truncated'] = True
        if type(job.get('id')) is int:
            row['decoderJob'] = job['id']
        observed = job.get('observedAt')
        if isinstance(observed, str) and PACKET_TIME.fullmatch(observed):
            row['observedAt'] = observed
        self.write(row)
