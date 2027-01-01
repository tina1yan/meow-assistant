"""Finite external read-only current-Boss HP journal. Not a complete combat-event log.
No hooks, injection, game writes/calls, scan, target lock, debug enabling or retry.
"""
from pathlib import Path
import argparse,hashlib,json,math,os,sys,time
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1])]
import preflight_readonly_pve_unlocked as preflight
from pve_npc_attribute_semantics import read_live_boss_sample
from probe_readonly_without_debug import execute_once
c,a,w=preflight.c,preflight.a,preflight.w
MAX_SECONDS=180;MAX_BYTES=16*1024*1024;MAX_CALLS=200000;INTERVAL=.5

class HealthJournal:
    def __init__(self,root,initial,*,observation_context=None):
        self.encounter=None;self.closed=False
        self.root=Path(root);self.stream=(self.root/'boss_health_samples.jsonl').open('x',encoding='utf-8',newline='\n')
        try:
            if observation_context is not None:
                from yylogs.boss_health import BossHealthRecorder
                self.encounter=BossHealthRecorder(Path(root)/'encounter',initial,**observation_context)
        except Exception:
            self.stream.close()
            raise
        self.hash=hashlib.sha256();self.last=None
        self.state={'schema':1,'kind':'boss_health_validation_not_complete_combat_log','account':'0356083817',
            'numeric_account_id_verified':False,'pve_only':True,'dungeon_sid':initial['dungeon_sid'],
            'space_id':initial['space_id'],'target_id':initial['target_id'],'state':'armed','samples':0,
            'start_observed':False,'start':None,'kill_verified':False,'complete':False,
            'target_lock_required':False,'members':{},'skill_details':{},'rdps':None,
            'death_observation':'not_yet_verified','reason':'waiting_for_verified_boss_hp_drop'}
        try:self.feed(initial,_initial=True)
        except Exception:
            self.stream.close()
            if self.encounter is not None:self.encounter.close('initial_diagnostic_journal_failed')
            raise
    def publish(self):
        tmp=self.root/'boss_health_status.tmp'
        with tmp.open('w',encoding='utf-8') as f:json.dump(self.state,f,ensure_ascii=False,allow_nan=False,indent=2);f.flush();os.fsync(f.fileno())
        os.replace(tmp,self.root/'boss_health_status.json')
    def feed(self,sample,*,_initial=False):
        from datetime import datetime
        if sample.get('boss_identity_verified') is not True or sample.get('attribute_representation_verified') is not True:raise ValueError('unverified_boss_health')
        if any(sample[k]!=self.state[k] for k in ('dungeon_sid','space_id','target_id')):raise ValueError('boss_scene_identity_changed')
        hp=sample['hp'];maximum=sample['hp_max']
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (hp,maximum)) or not 0<=hp<=maximum or maximum<=0:raise ValueError('invalid_hp')
        previous=self.last
        if previous:
            elapsed=(datetime.fromisoformat(sample['timestamp'])-datetime.fromisoformat(previous['timestamp'])).total_seconds()
            if elapsed<=0:raise ValueError('non_increasing_timestamp')
            if previous['hp_max']!=maximum:raise ValueError('boss_phase_changed_not_kill')
        row=json.dumps(sample,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n'
        if self.closed:raise ValueError('health_journal_closed')
        if self.encounter is not None and not _initial:self.encounter.feed(sample)
        self.stream.write(row);self.stream.flush();os.fsync(self.stream.fileno());self.hash.update(row.encode('utf-8'))
        if self.state['state']=='armed' and hp<maximum:
            observed=bool(previous and previous['hp']==maximum and elapsed<=2.5)
            self.state.update(state='recording',start_observed=observed,start={
                'lower':previous['timestamp'] if observed else None,'upper':sample['timestamp'],
                'kind':'observed_verified_boss_hp_drop' if observed else 'already_in_progress',
                'timing':'poll_interval_not_exact_hit_time'})
        if hp==0:self.state.update(state='awaiting_independent_kill_evidence',death_observation='zero_hp_not_kill_proof')
        self.state.update(samples=self.state['samples']+1,last_timestamp=sample['timestamp'],hp=hp,hp_max=maximum,
                          stream_sha256=self.hash.hexdigest(),reason='boss_health_samples_persisted_not_skill_damage_events')
        if self.encounter is not None:
            self.state['end_observation']=self.encounter.state.get('end_observation')
            self.state['boss_end_observed']=self.encounter.state.get('boss_end_observed',False)
            self.state['boss_health_window_complete']=self.encounter.state.get('boss_health_window_complete',False)
            if self.state['boss_end_observed']:
                self.state.update(state='boss_health_window_finished',end=self.encounter.state['end'],
                    reason='boss_dead_properties_persisted_health_window_only')
        self.last=sample.copy();self.publish()
    def close(self,reason):
        if self.closed:return
        self.closed=True
        try:
            if self.encounter is not None:
                self.encounter.close(reason)
                self.state['end_observation']=self.encounter.state.get('end_observation')
            self.state.update(state='stopped',reason=reason,complete=False);self.publish()
        finally:
            self.stream.close()

class Session(c.PveSession):
    def __init__(self,api,handle,report,total,*,cumulative=True):
        if type(cumulative) is not bool:raise ValueError('invalid_health_budget_mode')
        super().__init__(api,handle,report);self.total=total;self.cumulative=cumulative;self.deadline=time.monotonic()+2
    def read(self,address,size):
        if time.monotonic()>=self.deadline:raise c.ProbeFailure('boss_health_poll_deadline')
        if self.cumulative and (self.total['requested_bytes']+self.report['requested_bytes']+size>MAX_BYTES or self.total['read_calls_attempted']+self.report['read_calls_attempted']>=MAX_CALLS):
            raise c.ProbeFailure('boss_health_watch_budget')
        return super().read(address,size)

def watch(api,handle,base,pe,ctx,report,directory,seconds):
    initial=report['live_boss_sample'];journal=HealthJournal(directory,initial,observation_context={
        'game_pid':report['health_observation_pid'],'process_creation_ticks':int(report['expected_creation_ticks'])})
    total={'read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0};start=time.monotonic();reason='finite_watch_expired_not_kill';stop=Path(directory)/'STOP'
    try:
        while time.monotonic()-start<seconds:
            if stop.exists():reason='user_stop_file';break
            time.sleep(INTERVAL)
            if preflight.identity.creation_ticks(api,handle)!=report['expected_creation_ticks']:raise c.ProbeFailure('boss_health_process_identity_changed')
            local={'read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0}
            try:
                session=Session(api,handle,local,total)
                current=w.inspect_current(session,base,pe,a.EXPECTED_ENTITY)
                sample=read_live_boss_sample(session,current,base,selected_id=initial['target_id'],expected_scene=initial['space_id'],expected_sid=initial['dungeon_sid'],inspect_death_contract=report.get('inspect_boss_death_contract',False))
                journal.feed(sample)
                if journal.state.get('boss_end_observed') is True:
                    reason='boss_dead_properties_persisted_health_window_only'
                    break
            finally:
                for key in total:total[key]+=local[key]
        return {'status':reason,'samples':journal.state['samples'],'start_observed':journal.state['start_observed'],
                'kill_verified':False,'boss_end_observed':journal.state.get('boss_end_observed',False),
                'boss_health_window_complete':journal.state.get('boss_health_window_complete',False),
                'full_encounter_recording_ready':False,**total}
    except Exception as error:
        reason='terminal_read_or_scope_failure_no_retry:'+getattr(error,'operation',type(error).__name__)
        raise
    finally:journal.close(reason)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--pid',type=int,required=True);parser.add_argument('--game-root',required=True);parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args();config=json.loads((args.out.parent/'launch_config.json').read_text('utf-8-sig'))
    seconds=config.get('watch_seconds')
    if type(seconds) not in (int,float) or not 1<=seconds<=MAX_SECONDS or config.get('inspect_live_boss_sample') is not True:raise ValueError('explicit_finite_watch_config_required')
    pe=c.common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe');plan=preflight.identity.load_plan()
    def callback(api,handle,base,pe,ctx,report):
        report['expected_creation_ticks']=config['game_creation_native_utc_ticks']
        report['health_observation_pid']=config['game_pid']
        return watch(api,handle,base,pe,ctx,report,args.out.parent,seconds)
    result=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:preflight.collect(pid,root,pe,config,plan,on_verified=callback))
    with args.out.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,allow_nan=False,indent=2)
    print(json.dumps({'status':result['status'],'full_encounter_recording_ready':False}))
    return 0 if result['status']==preflight.SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
