"""Readiness-gated natural UI boundary preparation; no game access on import."""
import json

import pve_settlement_hook as hook
from verify_settlement_statistic_route import PINS, ROOT, panel_types, verify

PANEL_CLASS_PATH = ('package', 'loaded',
    'hexm.client.ui.windows.damage_statistic.damage_statistic_side_page', 'DamageStatisticController')


def inspect_panel_context(session, ctx, image, decoder):
    import probe_readonly_buff_dispatcher_helpers as helpers
    import pve_damage_receiver_identity as receiver
    import capture_pve_damage_entry as damage
    proof = verify()
    scope = hook.inspect_context(session, ctx, image, decoder)
    m = helpers.m
    klass, trail = m.t.raw_path(session, ctx['globals'], PANEL_CLASS_PATH, ctx['seed'])
    if klass.get('tag') != 0x4b:
        raise ValueError('panel_class_not_loaded_no_fallback')
    address = int(klass['pointer'], 16)
    header = session.read(address, 72)
    if header[8] != 11 or header[64] != 0x5a:
        raise ValueError('panel_class_layout')
    name = m.w.scalar(session, m.c.lua.value(header[24:40]))
    if name != 'DamageStatisticController':
        raise ValueError('panel_class_identity')
    previous, limit = m.t.METHOD, m.t.MAX_CLASSES
    try:
        m.t.METHOD, m.t.MAX_CLASSES = 'update_cur_damage_statistic', 16
        chain = m.t.class_method_chain(session, klass, ctx['seed'],
            session.api.main_module(session.handle, str(image.path)), image.image_size)
    finally:
        m.t.METHOD, m.t.MAX_CLASSES = previous, limit
    value = chain.pop('method', {'type': 'missing'})
    root = json.loads((ROOT / PINS['page'][0]).read_bytes())['chunk']
    spec = next(p for p in root['protos'] if p['path'] == 'main.13')
    try:
        body = receiver.verify_body(session, value, spec)
    except damage.own.c.ProbeFailure as exc:
        if exc.operation != 'prototype_metadata_unmaterialized':
            raise
        body = receiver.pending_body(session, value, spec)
    body['closure'] = value['pointer']
    types = {}
    for key, expected in panel_types().items():
        candidate, _ = m.t.raw_path(session, ctx['globals'],
            ('package', 'loaded', 'hexm.common.consts.damage_statistic_consts', key), ctx['seed'])
        observed = m.w.scalar(session, candidate)
        if type(observed) is not int or observed != expected:
            raise ValueError('panel_mode_constants_mismatch')
        types[key] = observed
    rebound, _ = m.t.raw_path(session, ctx['globals'], PANEL_CLASS_PATH, ctx['seed'])
    if rebound != klass or session.read(address, 72) != header:
        raise ValueError('panel_class_changed')
    session.report['panel_boundary_metadata'] = {'class_trail': trail, 'method_chain': chain,
        'saved_route_proof': proof, 'live_panel_instance_bound': False}
    return {**scope, 'panel_mode': True, 'panel_class': klass['pointer'], 'panel_types': types,
        'rpc_receiver_binding': scope['receiver_binding'], 'rpc_events': scope['events'],
        'receiver_binding': {'routes': [{'method': 'update_cur_damage_statistic', **body}]},
        'events': [{'pc': 84, 'event': 'E_MUZHUANG_SIDE_DAMAGE_UPDATE',
            'stat_type': types['DAMAGE_TYPE'], 'mode': 'PANEL_DAMAGE'}]}
