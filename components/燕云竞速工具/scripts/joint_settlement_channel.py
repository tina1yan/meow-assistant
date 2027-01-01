"""Optional natural-panel channel sharing a user-started collector session."""
import hashlib
import json
from pathlib import Path
import threading
import time

from yylogs.manual_recording import atomic_json


def prepare_context(config,folder,image):
    """Separate guarded preflight, no attachment or automatic retry."""
    import capture_pve_damage_entry as damage
    import pve_settlement_panel as panel
    own=damage.own;previous=own.Session;own.Session=damage.native.GuardedSession
    try:
        result=damage.native.execute_once(config['game_pid'],config['game_root'],
            probe_fn=lambda pid,root:own.collect(pid,root,image,config,own.identity.load_plan(),
                api=damage.native.CodeAPI(),inspector=lambda session,context:
                    panel.inspect_panel_context(session,context,image,own.c.common.make_decoder())))
    finally:own.Session=previous
    atomic_json(Path(folder)/'settlement_preflight.json',result)
    probe=result.get('game_probe') or {}
    if result.get('status')!=own.SUCCESS or probe.get('handle_closed') is not True:
        raise ValueError('settlement_preflight_failed_no_attach:'+str(probe.get('failed_operation') or result.get('status')))
    return probe['context']


class SettlementCaptureChannel:
    def __init__(self,folder,config,context):
        if (config.get('instrumentation_authorized') is not True
                or config.get('joint_manual_capture') is not True
                or config.get('observe_settlement_panel') is not True
                or type(config.get('settlement_postcombat_seconds')) is not int
                or not 1<=config['settlement_postcombat_seconds']<=90
                or context.get('panel_mode') is not True):
            raise ValueError('explicit_manual_settlement_configuration_required')
        from yylogs.runtime_scope import is_supported_pve_sid
        if not is_supported_pve_sid(context.get('dungeon_sid')):
            raise ValueError('settlement_pve_scope_required')
        self.folder=Path(folder);self.config=dict(config);self.context=dict(context)
        self.script=self.journal=None;self.lock=threading.RLock()
        self.armed=threading.Event();self.stopped=threading.Event();self.stop_attempted=False
        self.final_first_at=self.final_last_at=None
        self.final_not_before=None
        self.report={'schema':'yylogs.manual-settlement-channel/1','enabled':False,
            'snapshots':0,'schema_diagnostics':0,'actor_snapshot_counts':{},
            'script_unloaded':True,'hook_start_attempted':False,'cleanup_verified':False,
            'included_in_damage':False,'automatic_party_acquisition_complete':False,
            'requires_natural_panel_open':False,'game_function_called':False,
            'final_settlement_snapshots':0}

    def publish(self):atomic_json(self.folder/'settlement_status.json',self.report)

    def fail(self,error):
        self.report.update(error=str(error),enabled=False)
        self.stopped.set();self.publish()

    def start(self,session,*,shared_dispatch=None):
        import pve_settlement_hook as hook
        from yylogs.manual_capture_timing import manual_joint_limits
        limits=manual_joint_limits(self.config)
        self.context['agent_deadline_ms']=(limits['hard_seconds']+self.config['settlement_postcombat_seconds']+5)*1000
        context=dict(self.context)
        context.pop('shared_dispatch',None)
        if shared_dispatch is not None:
            if (not isinstance(shared_dispatch,dict)
                    or type(shared_dispatch.get('rva')) is not int
                    or shared_dispatch['rva']!=context.get('rva')
                    or shared_dispatch.get('original_prefix')!=context.get('expected_prefix')
                    or not isinstance(shared_dispatch.get('attached_prefix'),str)
                    or len(shared_dispatch['attached_prefix'])!=len(context['expected_prefix'])
                    or any(c not in '0123456789abcdef' for c in shared_dispatch['attached_prefix'])):
                raise ValueError('shared_dispatch_receipt_invalid')
            context['shared_dispatch']=dict(shared_dispatch)
            self.report['shared_dispatch_verified_by_parent']=True
        source=hook.agent_source(context)
        self.report['agent_source_sha256']=hashlib.sha256(source.encode()).hexdigest()
        self.journal=(self.folder/'hook_events.jsonl').open('x',encoding='utf-8',buffering=1)
        self.script=session.create_script(source,name='yylogs-manual-natural-settlement')
        self.script.on('message',self.message)
        self.report['script_unloaded']=False
        self.script.load();self.report['hook_start_attempted']=True
        self.script.exports_sync.start();self.script.exports_sync.arm()
        if not self.armed.wait(3) or self.stopped.is_set():raise ValueError('settlement_arm_ack_missing')
        self.report['enabled']=True;self.publish()

    def message(self,message,binary):
        import pve_settlement_hook as hook
        with self.lock:
            try:
                if binary or message.get('type')!='send' or self.journal is None:
                    raise ValueError('settlement_transport_or_lifetime')
                payload=message.get('payload');kind=payload.get('kind')
                if kind=='settlement_stat_snapshot':
                    if self.report['snapshots']>=128:raise ValueError('settlement_snapshot_bound')
                    payload=hook.accept_snapshot(payload,self.context,self.report['snapshots']+1)
                    self.report['snapshots']+=1
                    actor=hook.snapshot_actor(payload,self.context['own_entity_id'])
                    counts=self.report['actor_snapshot_counts'];counts[actor]=counts.get(actor,0)+1
                elif kind=='settlement_schema_diagnostic':
                    if self.report['schema_diagnostics']>=8:raise ValueError('settlement_diagnostic_bound')
                    payload=hook.accept_schema(payload,self.context);self.report['schema_diagnostics']+=1
                elif kind not in ('ready','armed','stopped','receiver_body_verified','diagnostic_error'):
                    raise ValueError('settlement_message_kind')
                encoded=json.dumps(payload,ensure_ascii=False,allow_nan=False)+'\n'
                if len(encoded.encode('utf-8'))>262144:raise ValueError('settlement_message_bound')
                self.journal.write(encoded)
                if kind=='settlement_stat_snapshot':
                    event=payload['event']
                    if (payload['source']=='natural_rpc_dungeon_show_statistic'
                            and event.get('event')=='E_DUNGEON_END_STATISTIC'
                            and event.get('mode')=='STAT_JIESUAN'
                            and type(event.get('stat_type')) is int and event['stat_type']==2):
                        now=time.monotonic()
                        if (self.final_first_at is None or (self.final_not_before is not None
                                and self.final_first_at<self.final_not_before)):
                            self.final_first_at=now
                        self.final_last_at=now
                        self.report['final_settlement_snapshots']+=1
                if kind=='armed':self.armed.set()
                if kind=='stopped':self.report['agent_stop']=payload;self.stopped.set()
                if kind=='diagnostic_error':self.fail(payload.get('message','settlement_diagnostic_error'))
                if kind in ('armed','stopped','settlement_stat_snapshot'):self.publish()
            except Exception as exc:self.fail(exc)

    def final_settlement_received(self,*,not_before=None):
        with self.lock:
            if not_before is not None:self.final_not_before=not_before
            return (self.final_last_at is not None and not self.stopped.is_set()
                and (self.final_not_before is None or self.final_last_at>=self.final_not_before))

    def wait_postcombat(self,seconds,stop_requested):
        if type(seconds) is not int or not 1<=seconds<=90:raise ValueError('postcombat_wait_bound')
        deadline=time.monotonic()+seconds
        self.report.update(phase='waiting_for_settlement',postcombat_seconds=seconds);self.publish()
        while not self.stopped.is_set():
            reason=stop_requested()
            if reason:return str(reason)
            now=time.monotonic()
            # Drain the same final RPC batch; never require a detail-panel click.
            with self.lock:
                if self.final_settlement_received():
                    first=max(self.final_first_at,self.final_not_before or self.final_first_at)
                    if now-self.final_last_at>=.75 or now-first>=3:
                        self.report['postcombat_end']='settlement_final_received';self.publish()
                        return 'settlement_final_received'
            remaining=deadline-now
            if remaining<=0:return 'settlement_wait_timeout'
            self.stopped.wait(min(.1,remaining))
        return 'settlement_channel_stopped'

    def stop(self):
        if self.stop_attempted:return
        self.stop_attempted=True
        if self.script is not None and self.report['hook_start_attempted']:
            try:self.script.exports_sync.stop()
            except Exception as exc:self.report['stop_error']=str(exc)

    def close(self):
        self.stop()
        if self.script is not None and self.report['script_unloaded'] is not True:
            try:self.script.unload();self.report['script_unloaded']=True
            except Exception as exc:self.report['unload_error']=str(exc)
        if self.report['script_unloaded'] is True:
            with self.lock:
                if self.journal is not None:
                    self.journal.flush();self.journal.close();self.journal=None

    def finalize(self,*,parent_session_detached):
        if parent_session_detached and self.journal is not None:
            with self.lock:self.journal.flush();self.journal.close();self.journal=None
        self.report.update(parent_session_detached=parent_session_detached,enabled=False,phase='finished',
            cleanup_verified=parent_session_detached and self.report['script_unloaded'] is True)
        self.publish();return dict(self.report)
