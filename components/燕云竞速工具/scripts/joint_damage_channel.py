"""Bounded damage sidecar on the Buff collector's existing Frida session.

Disabled unless supplied explicitly. No attach, process lookup, retry, or duration
extension without explicit manual configuration. No completeness/RD claim.
"""
from yylogs.runtime_scope import is_supported_pve_sid
from datetime import datetime
import hashlib
import json
from pathlib import Path
import threading
import time

ROOT = Path(__file__).resolve().parents[1]


class DamageCaptureChannel:
    def __init__(self, folder, config, context, *, clock=time.time):
        from yylogs.manual_capture_timing import manual_joint_limits
        limits=manual_joint_limits(config)
        seconds = limits['battle_seconds'] if limits else config.get('damage_probe_seconds')
        if config.get('instrumentation_authorized') is not True or type(seconds) is not int or not 1 <= seconds <= (600 if limits else 30):
            raise ValueError('bounded_authorized_damage_probe_required')
        if config.get('duration_seconds') != seconds:
            raise ValueError('joint_probe_duration_mismatch')
        self.limits=limits
        self.first_boss_damage_monotonic=None
        for key in ('scene_id', 'own_entity_id', 'G', 'global_state', 'seed', 'receiver_binding'):
            if key not in context or context[key] is None:
                raise ValueError('missing_damage_context_' + key)
        if not is_supported_pve_sid(context.get('dungeon_sid')) or context.get('in_verified_pve') is not True:
            raise ValueError('verified_pve_damage_context_required')
        self.folder, self.config, self.context = Path(folder), dict(config), dict(context)
        self.clock = clock
        self.script = self.journal = None
        self.armed = threading.Event()
        self.lock = threading.RLock()
        self.last_journal_flush=time.monotonic()
        self.failed = False
        self.stop_attempted = False
        self.report = {'schema': 'yylogs.joint-damage-probe/1', 'session_id': self.folder.name,
                       'game_pid': config['game_pid'],
                       'process_creation_ticks': int(config['game_creation_native_utc_ticks']),
                       'scene_id': context['scene_id'], 'dungeon_sid': context['dungeon_sid'],
                       'own_entity_id': context['own_entity_id'], 'clock': 'host_unix_epoch_ms',
                       'maximum_seconds': seconds, 'wait_seconds': limits['wait_seconds'] if limits else 0,
                       'manual_joint_capture':bool(limits), 'damage_candidates': 0,
                       'settlement_diagnostic_records': 0,
                       'settlement_diagnostics_disabled': False,
                       'settlement_diagnostics_included_in_damage': False,
                       'target_id': config.get('joint_target_id'),
                       'hook_start_attempted': False, 'script_unloaded': None,
                       'parent_session_detached': None, 'cleanup_verified': False,
                       'full_logging_verified': False, 'rdps_supported': False,
                       'pending_receiver_methods':[r['method'] for r in context.get('receiver_binding',{}).get('routes',[]) if r.get('verification_state')=='pending_natural_callback'],
                       'naturally_verified_receiver_methods':[]}

    def _fail(self, reason):
        self.failed = True
        self.report['error'] = reason
        if hasattr(self, 'parent_stop'):
            self.parent_stop.set()

    def start(self, session, parent_stop):
        self.parent_stop = parent_stop
        lifetime=self.limits['hard_seconds'] if self.limits else self.config['damage_probe_seconds']
        spec = {**self.context, 'agent_deadline_ms': (lifetime + 5) * 1000}
        if self.limits:
            spec.update(max_records=0,max_decode_calls=0)
        self.report['record_limit']=spec.get('max_records')
        self.report['decode_call_limit']=spec.get('max_decode_calls')
        self.report['capacity_mode']='no_count_limit' if self.limits else 'bounded_probe'
        source = (ROOT / 'scripts/pve_damage_entry_probe.js').read_text('utf-8').replace('__CONFIG__', json.dumps(spec))
        source += '\n' + (ROOT / 'scripts/pve_damage_receiver_context.js').read_text('utf-8')
        self.report['agent_source_sha256'] = hashlib.sha256(source.encode()).hexdigest()
        self.journal = (self.folder / 'entry_events.jsonl').open('x', encoding='utf-8', buffering=65536)
        self.last_journal_flush=time.monotonic()
        self.script = session.create_script(source, name='yylogs-joint-bounded-damage-probe')
        self.script.on('message', self.message)
        self.script.load()
        self.report['script_unloaded'] = False
        self.report['hook_start_attempted'] = True
        self.script.exports_sync.start()
        self.script.exports_sync.arm()
        if not self.armed.wait(3):
            raise ValueError('damage_arm_ack_missing')
        if self.failed:
            raise ValueError('damage_channel_failed_during_arm')

    def message(self, msg, data):
        with self.lock:
            if data:
                self._fail('unexpected_damage_binary_payload')
                return
            if self.journal is None or self.journal.closed:
                self._fail('damage_message_outside_journal_lifetime')
                return
            try:
                payload = msg.get('payload', {})
                kind = payload.get('kind')
                if kind == 'settlement_diagnostic' and not self._accept_settlement_diagnostic(payload):
                    return
                self.journal.write(json.dumps({'received_at': datetime.now().astimezone().isoformat(),
                                                'message': msg}, ensure_ascii=False, allow_nan=False) + '\n')
                if time.monotonic()-self.last_journal_flush>=1:
                    self.journal.flush();self.last_journal_flush=time.monotonic()
                if msg.get('type') == 'error' or kind == 'diagnostic_error':
                    self._fail('damage_agent_error')
                if kind == 'armed':
                    if payload.get('scene') != {k: self.context[k] for k in ('scene_id', 'dungeon_sid')}:
                        self._fail('damage_arm_scene_mismatch')
                        return
                    self.report['armed_unix_ms'] = self.clock() * 1000
                    self.armed.set()
                if kind == 'receiver_body_verified':
                    method=payload.get('method')
                    if method not in self.report['pending_receiver_methods'] or payload.get('verification_state')!='verified_natural_callback':
                        self._fail('unexpected_receiver_body_verification')
                        return
                    if method not in self.report['naturally_verified_receiver_methods']:
                        self.report['naturally_verified_receiver_methods'].append(method)
                    from yylogs.manual_recording import atomic_json
                    atomic_json(self.folder/'damage_receiver_status.json',{
                        'pending_methods':[m for m in self.report['pending_receiver_methods'] if m not in self.report['naturally_verified_receiver_methods']],
                        'verified_methods':self.report['naturally_verified_receiver_methods'],
                        'game_function_called':False})
                if kind == 'settlement_diagnostic':
                    return
                if kind == 'damage_candidate':
                    if (self.context.get('receiver_binding',{}).get('deferred_body_verification') is True
                        and (payload.get('event_identity_bound') is not True or not payload.get('receiver_context'))):
                        self._fail('damage_before_verified_receiver_body')
                        return
                    receiver_method=(payload.get('receiver_context') or {}).get('method')
                    if (receiver_method in self.report['pending_receiver_methods']
                        and receiver_method not in self.report['naturally_verified_receiver_methods']):
                        self._fail('damage_before_verified_receiver_body')
                        return
                    if not self.armed.is_set():
                        self._fail('damage_before_arm_ack')
                    if payload.get('scene') != {k: self.context[k] for k in ('scene_id', 'dungeon_sid')}:
                        self._fail('damage_candidate_scene_mismatch')
                    receiver=payload.get('receiver_context') or {}
                    if (self.first_boss_damage_monotonic is None and self.config.get('joint_target_id')
                        and receiver.get('receiver_identity_verified') is True
                        and receiver.get('receiver_entity_id')==self.config['joint_target_id']
                        and type((payload.get('fields') or {}).get('damage')) in (int,float)
                        and payload['fields']['damage']>0):
                        self.first_boss_damage_monotonic=time.monotonic()
                        self.report['first_boss_candidate_observed_unix_ms']=payload.get('observed_unix_ms')
                    self.report['damage_candidates'] += 1
                if kind == 'stopped':
                    self.report['agent_stop'] = payload
                    if payload.get('reason') == 'record_budget' and not payload.get('errors', 0):
                        # Exhausting the bounded damage sample is local to this
                        # sidecar; it must not terminate self-Buff observation.
                        self.report['bounded_stop_reason'] = 'record_budget'
                    elif payload.get('reason') != 'host_requested' or payload.get('errors', 0):
                        self._fail('damage_agent_stopped_early')
            except Exception as exc:
                self._fail('damage_journal_error:' + str(exc))

    def _accept_settlement_diagnostic(self, payload):
        # Optional evidence must never stop or arm the ordinary damage channel.
        if self.report['settlement_diagnostics_disabled']:
            return False
        try:
            from yylogs.settlement_diagnostics import validate_diagnostic
            validate_diagnostic(payload, self.report['settlement_diagnostic_records'] + 1,
                                scene={k: self.context[k] for k in ('scene_id', 'dungeon_sid')})
            receiver = payload['receiver_context']
            schemas = self.context.get('receiver_binding', {}).get('event_schemas', [])
            if not any(s.get('event_id') == receiver['event_id']
                       and s.get('event_name') == 'HarmText' and s.get('diagnostic_only') is True
                       for s in schemas):
                raise ValueError('settlement_event_not_bound_in_preflight')
            if not self.armed.is_set():
                raise ValueError('settlement_before_arm_ack')
            if (receiver['method'] in self.report['pending_receiver_methods']
                    and receiver['method'] not in self.report['naturally_verified_receiver_methods']):
                raise ValueError('settlement_before_verified_receiver_body')
        except (ValueError, TypeError, KeyError, OverflowError):
            self.report['settlement_diagnostics_disabled'] = True
            self.report['settlement_diagnostic_rejection'] = 'optional_evidence_rejected'
            return False
        self.report['settlement_diagnostic_records'] += 1
        return True

    def stop(self):
        if self.stop_attempted:
            return
        self.stop_attempted = True
        if self.script is not None:
            try:
                self.script.exports_sync.stop()
            except Exception as exc:
                self._fail('damage_stop_rpc_error:' + str(exc))
        self.report['stopped_unix_ms'] = self.clock() * 1000

    def close(self):
        if self.report.get('script_unloaded') is True:return
        if self.script is not None:
            try:
                self.script.unload()
                self.report['script_unloaded'] = True
            except Exception as exc:
                self._fail('damage_unload_error:' + str(exc))
        with self.lock:
            if self.journal is not None and not self.journal.closed:
                import os
                self.journal.flush()
                os.fsync(self.journal.fileno())
                self.journal.close()

    def finalize(self, *, parent_session_detached):
        self.report['parent_session_detached'] = parent_session_detached
        self.report['cleanup_verified'] = (self.report['script_unloaded'] is True
                                           and parent_session_detached is True)
        self.report['status'] = 'diagnostic_failed' if self.failed else 'bounded_observations_only'
        if not self.report['cleanup_verified']:
            self.report['status'] = 'cleanup_unverified'
        journal = self.folder / 'entry_events.jsonl'
        if journal.exists():
            with journal.open('rb') as source:
                self.report['journal_sha256'] = hashlib.file_digest(source,'sha256').hexdigest()
        with (self.folder / 'damage_capture_result.json').open('x', encoding='utf-8') as out:
            json.dump(self.report, out, ensure_ascii=False, allow_nan=False, indent=2)
        return dict(self.report)
