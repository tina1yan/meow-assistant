"""Same-session bounded Boss HP/death observer for manual Buff acquisition.

Imports do not access the game. A user click is permission to prepare, not a
combat edge. No target lock or gameplay calls/writes. The armed full-health
baseline allows one same-session retry for a single verified read race only.
"""
from pathlib import Path
import hashlib
import json
import threading
import time
from yylogs.manual_recording import atomic_json
from probe_process_readonly import ProbeFailure

class BossBoundaryPreparationFailure(ProbeFailure):
    """Carry a compact nested failure through the outer no-attach preflight."""
    def __init__(self, failure, reason):
        self.boundary_preflight = dict(failure or {})
        super().__init__("boss_boundary_preflight_failed",
                         detail="Boss 边界准备失败；不开始 Buff Hook：" + str(reason))


FLAGS=("inspect_named_roots inspect_property_metadata inspect_runtime_routes "
       "inspect_server_property_schema inspect_server_property_dispatch inspect_server_area_metadata "
       "inspect_area_prop_code inspect_area_prop_followup inspect_area_adapter_leaves "
       "inspect_area_native_binding inspect_area_property_roots inspect_area_property_gc_object "
       "inspect_area_map_native inspect_area_map_lookup inspect_area_map_backing inspect_map_index_code "
       "inspect_property_hash inspect_property_key_buckets inspect_verified_native_values "
       "inspect_nested_native_values inspect_attribute_salt_code decode_attribute_values "
       "inspect_scene_boss_bits inspect_live_boss_sample inspect_boss_death_contract").split()

ARMED_BASELINE_RETRY_OPERATION="native_named_property_group_changed"
ARMED_BASELINE_RETRY_DELAY_SECONDS=0.1


def read_armed_boss_baseline(health,session,base,pe,own_entity_id,selected_id,scene_id,dungeon_sid,audit=None):
    """Retry one transient grouped-value race after revalidating the live scope."""
    if audit is not None:
        audit.update(attempt_count=0,outcome="not_needed",operation=None)
    for attempt in range(2):
        try:
            current=health.w.inspect_current(session,base,pe,own_entity_id)
            sample=health.read_live_boss_sample(session,current,base,selected_id=selected_id,
                expected_scene=scene_id,expected_sid=dungeon_sid,inspect_death_contract=True)
            if audit is not None:
                audit["outcome"]="recovered" if attempt else "succeeded_without_retry"
            return sample,attempt
        except ProbeFailure as exc:
            if attempt or exc.operation!=ARMED_BASELINE_RETRY_OPERATION:
                if audit is not None:
                    audit.update(outcome="stopped",operation=exc.operation)
                raise
            if audit is not None:
                audit.update(attempt_count=1,outcome="retrying",operation=exc.operation)
            time.sleep(ARMED_BASELINE_RETRY_DELAY_SECONDS)
    raise AssertionError("bounded Boss baseline retry exhausted")

# A grouped-value mismatch rejects an inconsistent snapshot, not the Boss identity.
BOSS_SAMPLE_RETRY_OPERATIONS={"native_named_property_value_changed","native_named_property_key_changed","live_boss_path_changed",
                              "native_named_property_group_changed"}
BOSS_SAMPLE_RETRY_DELAY_SECONDS=0.05

# A missing local entity can be a transient scene update immediately after
# death. It is not a new start-up preflight failure once this observer has
# already watched a full-health baseline and recorded combat.
TARGET_UNAVAILABLE_OPERATIONS={"death_runtime_npc_identity","death_runtime_npc_changed",
                               "live_boss_local_identity_missing",
                               "live_boss_server_identity_missing","live_boss_required_property_unavailable",
                               "live_boss_end_identity_changed"}

def read_live_boss_sample_with_retry(health,session,current,base,pe,own_entity_id,selected_id,scene_id,dungeon_sid,*,inspect_death_contract=True):
    """Retry one sample after a fresh actor-scope read; never repeat a second race."""
    for attempt in range(2):
        try:
            sample=health.read_live_boss_sample(session,current,base,selected_id=selected_id,
                expected_scene=scene_id,expected_sid=dungeon_sid,inspect_death_contract=inspect_death_contract)
            return sample,current,attempt
        except ProbeFailure as exc:
            if attempt or exc.operation not in BOSS_SAMPLE_RETRY_OPERATIONS:
                raise
            time.sleep(BOSS_SAMPLE_RETRY_DELAY_SECONDS)
            current=health.w.inspect_current(session,base,pe,own_entity_id)
    raise AssertionError("bounded Boss sample retry exhausted")

def baseline_failure_reason(sample, *, after_arm=False):
    """Describe why a full-health combat baseline is unavailable without inferring death."""
    hp=sample.get("hp")
    maximum=sample.get("hp_max")
    prefix="Hook 就绪后" if after_arm else "开始准备时"
    if type(hp) not in (int,float) or type(maximum) not in (int,float) or maximum<=0:
        return prefix+"Boss 血量基线无效；无法确认开战起点，死亡未确认。"
    if hp<=0:
        return prefix+f"读到 Boss HP 为 {hp:g}/{maximum:g}，但没有有效死亡证据；不确认击杀。"
    if hp<maximum:
        return prefix+f"Boss 已非满血（{hp:,.0f}/{maximum:,.0f}）；无法建立开战前基线，死亡未确认。"
    if hp>maximum:
        return prefix+f"Boss 血量超出最大值（{hp:,.0f}/{maximum:,.0f}）；基线无效，死亡未确认。"
    return None

def make_config(identity,scope):
    from yylogs.encounter_end import VALIDATED_DEATH_SIDS
    from yylogs.runtime_scope import require_pve_sid
    if scope.get("pve_verified") is not True:
        raise ValueError("PVE configuration membership must be verified")
    require_pve_sid(scope.get("dungeon_sid"))
    from yylogs.runtime_scope import entity_id
    entity_id(scope.get("own_entity_id"))
    return {**{k:identity[k] for k in ("game_pid","game_root","game_creation_native_utc_ticks")},
            **{k:True for k in FLAGS},"pve_sid":scope["dungeon_sid"],
            "require_unique_scene_boss":True,"target_lock_required":False,
            "expected_entity_id":scope["own_entity_id"],
            "automatic_death_validated":scope["dungeon_sid"] in VALIDATED_DEATH_SIDS,
            "observe_boss_debuff":identity.get("observe_boss_debuff") is True,
            "observe_boss_qi":identity.get("joint_manual_capture") is True,
            "maximum_observer_seconds":identity.get("duration_seconds",600)+identity.get("wait_for_pull_seconds",0)+5,
            "joint_manual_capture":identity.get("joint_manual_capture",False)}

def boundary_preflight_reason(result):
    """Translate nested preflight fields into one actionable UI reason."""
    probe=result.get("game_probe") or result or {}
    operation=probe.get("failed_operation")
    status=probe.get("status") or result.get("status")
    if operation=="scene_boss_not_unique_no_target_guess":
        return "scene_boss_not_unique"
    if operation in ("live_boss_local_identity_missing","live_boss_server_identity_missing"):
        return "boss_identity_not_loaded"
    if operation in ("unlocked_preflight_read_budget","read_budget"):
        return "read_budget"
    if operation in ("unlocked_preflight_static_identity","header_identity","postpatch_live_code_changed",
                     "image_changed","postpatch_evidence_hash","postpatch_evidence_plan"):
        return "game_version_mismatch"
    return str(operation or status or "boss_boundary_preflight_failed")

class ManualBossBoundary:
    def __init__(self,folder,identity,scope):
        self.folder=Path(folder);self.config=make_config(identity,scope);self.scope=dict(scope)
        self.stop_event=threading.Event();self.ready=threading.Event();self.thread=None
        self.debuff_journal=None;self.qi_journal=None;self.name_journal=None;self.member_health_journal=None;self.failure=None
        self.close_reason="observation_stopped_without_verified_end";self.error=None;self.finished=False;self.initialized=False;self.status={"phase":"preparing"}
    def publish(self,phase,**extra):
        self.status={"phase":phase,"manual_switch_is_combat_boundary":False,
                     "target_lock_required":False,"boundary_live_validation_pending":True,
                     "automatic_death_validated":self.config["automatic_death_validated"],
                     "own_entity_id":self.scope["own_entity_id"],"dungeon_sid":self.scope["dungeon_sid"],**extra}
        atomic_json(self.folder/"encounter_status.json",self.status)
    def prepare(self):
        self.publish("preparing")
        self.thread=threading.Thread(target=self._run,name="yylogs-boss-boundary",daemon=False);self.thread.start()
        if not self.ready.wait(10):
            self.stop_event.set();raise ValueError("Boss 边界准备超时；不开始 Buff Hook")
        if not self.initialized:raise BossBoundaryPreparationFailure(self.failure,self.error)
    def stop_reason(self):
        if self.error:return "boss_boundary_failed"
        if self.finished:return "boss_death_observed"
        return False
    def target_unavailable(self,error,state,target_id):
        """End only this target's read channel; preserve the other collectors."""
        operation=str(getattr(error,"operation",None) or error)
        if operation not in TARGET_UNAVAILABLE_OPERATIONS:
            return False
        if self.debuff_journal:self.debuff_journal.unavailable(operation)
        self.publish("target_unavailable",target_id=target_id,start=state.get("start"),
                     warning=operation,manual_stop_required=True,kill_verified=False,
                     boss_end_observed=False,other_capture_channels_continue=True)
        return True
    def close(self, reason="observation_stopped_without_verified_end"):
        self.close_reason=("manual_stop_not_boss_death" if reason=="operator_requested" else str(reason))
        self.stop_event.set()
        if self.thread:self.thread.join(10)
        if self.thread and self.thread.is_alive():raise RuntimeError("Boss 观测读线程未退出；保留诊断，不允许声称完整战斗")
        if self.debuff_journal:self.debuff_journal.close()
    def _run(self):
        try:
            import watch_readonly_boss_health as health
            from yylogs.boss_health import BossHealthRecorder
            cfg=self.config;preflight=health.preflight
            pe=health.c.common.PE(Path(cfg["game_root"])/"Engine/Binaries/Win64r/yysls.exe")
            plan=preflight.identity.load_plan()
            if hashlib.sha256(pe.data).hexdigest()!=plan["selected_image_sha256"]:raise ValueError("image_changed")
            def watch(api,handle,base,pe,ctx,report):
                initial=report["live_boss_sample"]
                if (initial["space_id"]!=self.scope["scene_id"] or initial["dungeon_sid"]!=self.scope["dungeon_sid"]
                        or ctx["entity_id"]!=self.scope["own_entity_id"]):raise ValueError("Buff 与 Boss 不是同一场景/角色")
                reason=baseline_failure_reason(initial)
                if reason:raise ValueError(reason)
                # Preparation validates the observer, but its full-health baseline
                # must be refreshed AFTER Buff Hook arming so both clocks overlap.
                self.initialized=True;self.publish("waiting_for_buff_arm",target_id=initial["target_id"]);self.ready.set()
                while not self.stop_event.wait(.1):
                    if (self.folder/"armed.json").exists():break
                if self.stop_event.is_set():return {"status":"cancelled_before_buff_arm"}
                local={"read_calls_attempted":0,"requested_bytes":0,"bytes_transferred":0}
                zero={"read_calls_attempted":0,"requested_bytes":0,"bytes_transferred":0}
                session=health.Session(api,handle,local,zero,**({'cumulative':False} if cfg['joint_manual_capture'] else {}))
                baseline_retry_audit={}
                try:
                    initial,baseline_retry_count=read_armed_boss_baseline(health,session,base,pe,
                        self.scope["own_entity_id"],initial["target_id"],initial["space_id"],initial["dungeon_sid"],
                        audit=baseline_retry_audit)
                finally:
                    report["post_arm_baseline_retry"]=dict(baseline_retry_audit)
                report["post_arm_baseline_retry_count"]=baseline_retry_count
                reason=baseline_failure_reason(initial,after_arm=True)
                if reason:raise ValueError(reason)
                recorder=BossHealthRecorder(self.folder,initial,game_pid=cfg["game_pid"],process_creation_ticks=int(cfg["game_creation_native_utc_ticks"]), own_entity_id=self.scope["own_entity_id"], account=None)
                if cfg.get("observe_boss_debuff"):
                    from boss_debuff_observer import BossDebuffJournal
                    self.debuff_journal=BossDebuffJournal(self.folder,self.scope,initial["target_id"],manual_joint_capture=cfg['joint_manual_capture'])
                total={"read_calls_attempted":0,"requested_bytes":0,"bytes_transferred":0}
                sample_races={"retries":0,"gaps":0}
                if cfg["joint_manual_capture"]:
                    from pve_actor_names import ActorNameJournal
                    self.name_journal=ActorNameJournal(self.folder,self.scope,cfg)
                    try:
                        from member_health_observer import MemberHealthJournal
                        self.member_health_journal=MemberHealthJournal(self.folder,self.scope,cfg)
                    except Exception as exc:
                        # Optional member HP must never prevent the authorized capture.
                        try:atomic_json(self.folder/"member_health_status.json",{"status":"unavailable",
                            "reason":str(exc),"live_validated":False})
                        except OSError:pass
                death_check_disabled=False;death_check_error=None
                began=time.monotonic();reason="observation_stopped_without_verified_end"
                try:
                    if cfg.get("observe_boss_qi"):
                        from manual_boss_qi import ManualBossQiJournal
                        self.qi_journal=ManualBossQiJournal(
                            self.folder,initial,game_pid=cfg["game_pid"],
                            creation_ticks=cfg["game_creation_native_utc_ticks"],
                            own_entity_id=self.scope["own_entity_id"])
                    self.publish("waiting_for_pull",buff_hook_armed=True,target_id=initial["target_id"],hp=initial["hp"],hp_max=initial["hp_max"],post_arm_baseline_retry_count=baseline_retry_count);self.ready.set()
                    poll_due=time.monotonic()+.5
                    while not self.stop_event.wait(max(0,poll_due-time.monotonic())):
                        # Schedule start-to-start; slow optional reads must not
                        # add another full sleep to every sampling interval.
                        poll_due=time.monotonic()+.5
                        if time.monotonic()-began>cfg["maximum_observer_seconds"]:raise ValueError("boundary_safety_cap_not_kill")
                        if preflight.identity.creation_ticks(api,handle)!=cfg["game_creation_native_utc_ticks"]:raise ValueError("boss_process_identity_changed")
                        local={"read_calls_attempted":0,"requested_bytes":0,"bytes_transferred":0}
                        try:
                            session=health.Session(api,handle,local,total,**({'cumulative':False} if cfg['joint_manual_capture'] else {}))
                            current=health.w.inspect_current(session,base,pe,self.scope["own_entity_id"])
                            try:
                                sample,current,retries=read_live_boss_sample_with_retry(health,session,current,base,pe,
                                    self.scope["own_entity_id"],initial["target_id"],initial["space_id"],initial["dungeon_sid"],
                                    inspect_death_contract=not death_check_disabled)
                                sample_races["retries"]+=retries
                            except Exception as exc:
                                if isinstance(exc,ProbeFailure) and exc.operation.startswith("death_runtime_"):
                                    death_check_disabled=True;death_check_error=exc.operation
                                    current=health.w.inspect_current(session,base,pe,self.scope["own_entity_id"])
                                    try:
                                        sample=health.read_live_boss_sample(session,current,base,selected_id=initial["target_id"],
                                            expected_scene=initial["space_id"],expected_sid=initial["dungeon_sid"],inspect_death_contract=False)
                                    except Exception as retry_exc:
                                        if self.target_unavailable(retry_exc,recorder.state,initial["target_id"]):
                                            reason="target_unavailable_not_verified_death"
                                            return {"status":reason,"manual_stop_required":True}
                                        elif not isinstance(retry_exc,ProbeFailure) or retry_exc.operation not in BOSS_SAMPLE_RETRY_OPERATIONS:
                                            raise
                                        else:
                                            sample_races["gaps"]+=1
                                            gap={"timestamp":health.w.now(),"reason":"boss_health_sample_race","operation":retry_exc.operation,
                                                 "retry_attempts":1,"total_gap_count":sample_races["gaps"]}
                                            recorder.state["gaps"].append(gap)
                                            recorder.recorder.publish()
                                            with (self.folder/"boss_health_sample_gaps.jsonl").open("a",encoding="utf-8",newline="\n") as stream:
                                                stream.write(json.dumps(gap,ensure_ascii=False,separators=(",",":"))+"\n")
                                                stream.flush()
                                            phase="in_combat" if recorder.state.get("start_observed") else "waiting_for_pull"
                                            self.publish(phase,buff_hook_armed=True,target_id=initial["target_id"],
                                                hp=recorder.state.get("last_boss_hp"),hp_max=recorder.state.get("health_max"),start=recorder.state.get("start"),
                                                health_sample_retry_count=sample_races["retries"],health_sample_gap_count=sample_races["gaps"],
                                                warning="boss_hp_sample_race_gap_retrying_next_poll")
                                            continue
                                    else:
                                        retries=0
                                elif self.target_unavailable(exc,recorder.state,initial["target_id"]):
                                    reason="target_unavailable_not_verified_death"
                                    return {"status":reason,"manual_stop_required":True}
                                elif not isinstance(exc,ProbeFailure) or exc.operation not in BOSS_SAMPLE_RETRY_OPERATIONS:raise
                                else:
                                    sample_races["gaps"]+=1
                                    gap={"timestamp":health.w.now(),"reason":"boss_health_sample_race","operation":exc.operation,
                                         "retry_attempts":1,"total_gap_count":sample_races["gaps"]}
                                    recorder.state["gaps"].append(gap)
                                    recorder.recorder.publish()
                                    with (self.folder/"boss_health_sample_gaps.jsonl").open("a",encoding="utf-8",newline="\n") as stream:
                                        stream.write(json.dumps(gap,ensure_ascii=False,separators=(",",":"))+"\n")
                                        stream.flush()
                                    phase="in_combat" if recorder.state.get("start_observed") else "waiting_for_pull"
                                    self.publish(phase,buff_hook_armed=True,target_id=initial["target_id"],
                                        hp=recorder.state.get("last_boss_hp"),hp_max=recorder.state.get("health_max"),start=recorder.state.get("start"),
                                        health_sample_retry_count=sample_races["retries"],health_sample_gap_count=sample_races["gaps"],
                                        warning="boss_hp_sample_race_gap_retrying_next_poll")
                                    continue
                            recorder.feed(sample)
                            if self.name_journal:
                                self.name_journal.observe(api,handle,current,base,pe)
                            if self.member_health_journal:
                                self.member_health_journal.observe(api,handle,current,base,pe,scheduled=True)
                            if self.qi_journal:
                                self.qi_journal.observe(api,handle,base,pe)
                            if self.debuff_journal and (not cfg["joint_manual_capture"] or recorder.state.get("start_observed")):
                                # Same verified handle/context, separate read counters. Boss
                                # status decoding must not consume the HP channel's budget.
                                buff_local={"read_calls_attempted":0,"requested_bytes":0,"bytes_transferred":0}
                                from boss_debuff_observer import SAMPLE_CALLS,SAMPLE_BYTES
                                buff_session=health.c.PveSession(api,handle,buff_local,
                                    max_calls=SAMPLE_CALLS,max_bytes=SAMPLE_BYTES)
                                self.debuff_journal.observe(buff_session,current,image_base=base,pe=pe)
                        finally:
                            for key in total:total[key]+=local[key]
                        state=recorder.state
                        if state.get("state")=="recording" and state.get("start_observed") is not True:raise ValueError("开战观测缺口过大，不能确认完整战斗起点")
                        if state.get("boss_end_observed") is True:
                            reason="boss_death_observed";self.finished=True
                            self.publish("boss_death_observed",start=state.get("start"),end=state.get("end"),target_id=initial["target_id"],kill_verified=False)
                            break
                        if recorder.recorder.terminal:raise ValueError("encounter_interrupted_not_kill:"+str(state.get("reason")))
                        self.publish("in_combat" if state.get("start_observed") else "waiting_for_pull",buff_hook_armed=True,target_id=initial["target_id"],hp=sample["hp"],hp_max=sample["hp_max"],start=state.get("start"),health_sample_retry_count=sample_races["retries"],health_sample_gap_count=sample_races["gaps"],death_check_disabled=death_check_disabled,death_check_error=death_check_error,manual_stop_required=bool(death_check_error))
                    return {"status":reason,**total}
                finally:
                    try:
                        if self.name_journal:
                            self.name_journal.close()
                        if self.member_health_journal:
                            self.member_health_journal.close()
                        if self.qi_journal:
                            self.qi_journal.close(reason)
                    finally:
                        recorder.close(self.close_reason if self.stop_event.is_set() and not self.finished else reason)
            result=health.execute_once(cfg["game_pid"],cfg["game_root"],probe_fn=lambda pid,root:preflight.collect(pid,root,pe,cfg,plan,on_verified=watch))
            atomic_json(self.folder/"boss_boundary_preflight.json",result)
            probe=result.get("game_probe") or result
            if result.get("status")!=preflight.SUCCESS or probe.get("handle_closed") is not True:
                self.failure={key:probe.get(key) for key in (
                    "status","failed_operation","error_detail","error_type","preflight_stage",
                    "read_calls_attempted","requested_bytes","bytes_transferred",
                    "maximum_read_calls","maximum_read_bytes","maximum_seconds",
                    "named_lookup_limits","handle_closed","handle_close_error")}
                if probe.get("post_arm_baseline_retry") is not None:
                    self.failure["post_arm_baseline_retry"]=probe["post_arm_baseline_retry"]
                raise ValueError(boundary_preflight_reason(result))
            if not self.initialized:raise ValueError("boss_observer_not_initialized")
        except Exception as exc:
            self.error=str(exc);self.publish("failed",error=self.error)
        finally:self.ready.set()
