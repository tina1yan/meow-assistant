"""Finite self Buff lifecycle acquisition prototype; not complete logging.
No game modifications beyond temporary Interceptor entry routing.
"""
from pathlib import Path
import argparse, datetime, hashlib, json, os, sys, threading, time
import pve_buff_lifecycle_context as lifecycle
helpers=lifecycle.helpers
m=helpers.m
ROOT=Path(__file__).resolve().parents[1]
AGENT=ROOT/"scripts/pve_buff_lifecycle_probe.js"

def write_capture_state(folder, *, phase, active, reason=None):
 """Current state is separate from immutable armed.json acknowledgement evidence."""
 state={"phase":phase,"active":active,"reason":reason,"scope":"self_only",
        "updated_at":datetime.datetime.now().astimezone().isoformat()}
 path=Path(folder)/"capture_state.json"
 temporary=path.with_name(path.name+f".{threading.get_ident()}.tmp")
 temporary.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf8")
 temporary.replace(path)
 return state

def capture_outcome(report):
 """A finite window ending is not proof of uninterrupted lifecycle coverage."""
 stop=report.get("agent_stop",{})
 if report.get("agent_error") or stop.get("diagnostics",{}).get("errors",0):
  return "diagnostic_error_stopped"
 if not stop and report.get("detached_event_observed"):
  return "unexpected_session_detach"
 if stop.get("reason")!="host_requested":
  return "finite_probe_ended_early"
 return "finite_self_buff_probe_finished"

def wait_capture_window(stopped,duration,stop_requested=None):
 deadline=time.monotonic()+duration
 while not stopped.is_set():
  reason=stop_requested() if stop_requested is not None else False
  if reason:return reason if isinstance(reason,str) else "operator_requested"
  remaining=deadline-time.monotonic()
  if remaining<=0:return "safety_cap"
  stopped.wait(min(remaining,0.1))
 return "agent_stopped"

def run(config,folder,*,stop_requested=None,context_inspector=None,damage_channel_factory=None,combat_started=None,
        settlement_channel_factory=None,postcombat_stop_requested=None,postcombat_begin=None):
 if config.get("instrumentation_authorized") is not True:
  raise ValueError("explicit_instrumentation_authorization_required")
 duration=config.get("duration_seconds",3)
 manual=config.get("manual_capture",False)
 if type(manual) is not bool:raise ValueError("manual_capture_flag")
 if type(duration) is not int or not 1<=duration<=(600 if manual else 180):
  raise ValueError("finite_pve_window_required")
 if manual and stop_requested is None:raise ValueError("manual_capture_stop_channel_required")
 if type(config.get("observe_display_status",False)) is not bool:raise ValueError("display_observation_flag")
 if type(config.get("observe_self_state",False)) is not bool or config.get("observe_self_state",False) and not config.get("observe_display_status",False):raise ValueError("self_state_requires_display_opt_in")
 from yylogs.manual_capture_timing import manual_joint_limits,ManualCombatWindow
 limits=manual_joint_limits(config)
 if limits and (damage_channel_factory is None or combat_started is None):raise ValueError("manual_joint_channels_and_combat_signal_required")
 if config.get("training_scope") is not None:lifecycle.training.validate(config["training_scope"])
 folder=Path(folder)
 if (folder/"capture_result.json").exists():raise FileExistsError("Never rerun evidence")
 report={"status":"preflight","hook_mounted":False,"script_unloaded":None,"session_detached":None,
         "events_captured":False,"buff_payload_read":False,"buff_property_observations":0,"display_status_notifications":0,"self_buff_state_snapshots":0,"initial_state_acknowledged":False,"display_lifecycle_verified":False,"full_coverage_verified":False,
         "gameplay_fields_modified":False,"anti_cheat_or_protection_modified":False,
         "automatic_retry":False,"background_collection_active":False}
 damage_channel=settlement_channel=None
 script=session=journal=display_journal=state_journal=boss_journal=None;stopped=threading.Event();arm_ack=threading.Event()
 write_capture_state(folder,phase="preflight",active=False)
 try:
  pe=m.c.common.PE(Path(config["game_root"])/"Engine/Binaries/Win64r/yysls.exe")
  plan=m.own.identity.load_plan()
  if hashlib.sha256(pe.data).hexdigest()!=plan["selected_image_sha256"]:raise ValueError("image_changed")
  decoder=m.c.common.make_decoder();old=m.own.Session;m.own.Session=m.n.GuardedSession
  try:
   preflight=m.n.execute_once(config["game_pid"],config["game_root"],probe_fn=lambda pid,root:
    m.own.collect(pid,root,pe,config,plan,api=m.n.CodeAPI(),inspector=lambda s,ctx:context_inspector(s,ctx,pe,decoder) if context_inspector else lifecycle.inspect_context(s,ctx,pe,decoder,require_pve=True,training_scope=config.get("training_scope"),observe_display_status=config.get("observe_display_status",False),observe_self_state=config.get("observe_self_state",False))))
  finally:m.own.Session=old
  (folder/"preflight.json").write_text(json.dumps(preflight,ensure_ascii=False,indent=2),encoding="utf8")
  if preflight["status"]!=m.own.SUCCESS:
   probe=preflight.get("game_probe") or {}
   partial=probe.get("buff_dispatcher_partial") or {}
   scope=partial.get("callback_diagnostic_context") or {}
   report["preflight_failure"]={"operation":probe.get("failed_operation"),
    "handle_closed":probe.get("handle_closed"),"scene_id":scope.get("scene_id"),
    "dungeon_sid":scope.get("dungeon_sid"),"pve_verified":scope.get("pve_verified"),
    "read_calls_attempted":probe.get("read_calls_attempted"),"requested_bytes":probe.get("requested_bytes")}
   nested=probe.get("boundary_preflight_failure")
   if isinstance(nested,dict):report["preflight_failure"]["boundary_preflight_failure"]=dict(nested)
   damage=probe.get("damage_preflight_failure")
   if isinstance(damage,dict):report["preflight_failure"]["damage_preflight_failure"]=dict(damage)
   raise ValueError("preflight_failed_no_attach:"+str(probe.get("failed_operation") or preflight["status"]))
  if stop_requested is not None and stop_requested():raise ValueError("operator_cancelled_before_attach")
  ctx=preflight["game_probe"]["context"]
  spec=dict(ctx["callback_diagnostic_context"])
  if manual and spec.get("pve_verified") is not True and spec.get("training_verified") is not True:
   raise ValueError("manual_capture_requires_fresh_verified_scene")
  verified=ctx["lifecycle_preflight"]
  if verified.get("ready") is not True or verified.get("self_capture_ready") is not True:
   raise ValueError("lifecycle_not_ready_no_attach")
  display_preflight=verified.get("display_preflight") or {}
  if display_preflight.get("available") is False:
   report["display_channel_available"]=False
   report["display_channel_unavailable_reason"]=display_preflight.get("unavailable_reason")
  sample=ctx["classes"]["native_dispatcher"]["code_sample"]
  spec.update(rva=int(sample["rva"],16),code_pins=verified["code_pins"],actions=verified["actions"],
   recipients=verified["recipients"],native_type_rva=0x58fcdfc,native_handlers_rva=0x2ff2cb0,
   max_callbacks=500000,max_records=10000,agent_deadline_ms=((limits["hard_seconds"] if limits else duration)+5)*1000)
  if limits:
   spec.update(manual_joint_capture=True,max_records=0,callback_window_ms=1000)
  report['buff_capacity_mode']='streamed_per_window' if limits else 'finite_probe'
  report['buff_record_limit']=spec['max_records']
  report['buff_callback_window_ms']=spec.get('callback_window_ms')
  report["boss_buff_event_channel"]=dict(verified.get("boss_event_channel") or {"enabled":False,"reason":"not_requested"})
  report["boss_buff_event_observations"]=0
  source=AGENT.read_text("utf8").replace("__CONFIG__",json.dumps(spec))
  sys.path.insert(0,str(ROOT/".tools/capture_dependencies"));import frida
  report["frida_version"]=frida.__version__
  report["frida_internal_privilege_behavior_audited"]=False
  report["collector_privilege_enable_requested"]=False
  journal=(folder/"buff_observations.jsonl").open("x",encoding="utf8",buffering=1)
  if config.get("observe_display_status"):
   display_journal=(folder/"display_status_notifications.jsonl").open("x",encoding="utf8",buffering=1)
  if config.get("observe_self_state"):
   state_journal=(folder/"self_buff_state_snapshots.jsonl").open("x",encoding="utf8",buffering=1)
  if spec.get("boss_event_observation",{}).get("enabled") is True:
   boss_journal=(folder/"boss_buff_events.jsonl").open("x",encoding="utf8",buffering=1)
  def message(msg,data):
   if data:report["unexpected_binary_payload"]=True;stopped.set();return
   payload=msg.get("payload",{})
   if payload.get("kind") in ("boss_buff_state_baseline","boss_buff_event_gap") or (payload.get("kind")=="buff_property_observation" and payload.get("recipient_kind")=="boss"):
    if boss_journal is None:report["agent_error"]=True;stopped.set();return
    binding=spec["boss_event_observation"]
    expected={"scene_id":spec["scene_id"],"dungeon_sid":spec["dungeon_sid"],"pve_verified":True,"training_verified":False}
    if payload.get("target_entity_id")!=binding["target_entity_id"] or payload.get("recipient_kind")!="boss" or payload.get("scene")!=expected:
     report["agent_error"]=True;stopped.set();return
    boss_journal.write(json.dumps(msg,ensure_ascii=False)+"\n")
    if payload["kind"]=="buff_property_observation":report["boss_buff_event_observations"]+=1
    if payload["kind"]=="boss_buff_event_gap":report["boss_buff_event_channel"].update(runtime_unavailable=payload.get("channel_disabled") is True,runtime_reason=payload.get("reason"))
    return
   if payload.get("kind")=="self_buff_state_snapshot":
    if state_journal is None:report["agent_error"]=True;stopped.set();return
    state_journal.write(json.dumps(msg,ensure_ascii=False)+"\n")
    report["self_buff_state_snapshots"]+=1
    if payload.get("phase")=="baseline":report["initial_state_baseline_received"]=True
    return
   if payload.get("kind")=="display_status_notification":
    if display_journal is None:report["agent_error"]=True;stopped.set();return
    display_journal.write(json.dumps(msg,ensure_ascii=False)+"\n")
    report["display_status_notifications"]+=1
    return
   journal.write(json.dumps(msg,ensure_ascii=False)+"\n")
   if msg.get("type")=="error":report["agent_error"]=True;stopped.set()
   payload=msg.get("payload",{})
   if payload.get("kind")=="buff_property_observation":
    report["buff_property_observations"]+=1;report["buff_payload_read"]=True
   if payload.get("kind")=="armed":
    if config.get("observe_self_state") and (payload.get("initial_state_acknowledged") is not True or report["self_buff_state_snapshots"]<1 or not report.get("initial_state_baseline_received")):
     report["agent_error"]=True;stopped.set();return
    report["initial_state_acknowledged"]=payload.get("initial_state_acknowledged",False)
    report["armed_acknowledged"]=True
    report["background_collection_active"]=True
    write_capture_state(folder,phase="armed",active=True)
    (folder/"armed.json").write_text(json.dumps({"armed":True,"acknowledgement_only":True,"current_state_file":"capture_state.json","scope":"self_only","duration_seconds":duration}),encoding="utf8")
    arm_ack.set()
   if payload.get("kind")=="diagnostic_error":report["agent_error"]=True;stopped.set()
   if payload.get("kind")=="stopped":
    report["agent_stop"]=payload
    if payload.get("hook_detached") is True:
     report["background_collection_active"]=False
     write_capture_state(folder,phase="agent_stopped",active=False,reason=payload.get("reason"))
    stopped.set()
  session=frida.get_local_device().attach(config["game_pid"]);report["session_detached"]=False
  def detached(*args):
   report["detached_event_observed"]=True
   report["background_collection_active"]=False
   stopped.set()
  session.on("detached",detached)
  script=session.create_script(source,name="yylogs-self-buff-lifecycle-prototype");script.on("message",message)
  script.load();report["script_unloaded"]=False
  report["hook_start_attempted"]=True
  shared_dispatch=script.exports_sync.start();report["hook_mounted"]=True
  if damage_channel_factory is not None:
   damage_channel=damage_channel_factory(ctx)
   damage_channel.start(session,stopped)
  if settlement_channel_factory is not None:
   settlement_channel=settlement_channel_factory(ctx)
   if settlement_channel is not None:
    try:settlement_channel.start(session,shared_dispatch=shared_dispatch)
    except Exception as exc:settlement_channel.fail(exc);settlement_channel.close()
  script.exports_sync.arm()
  if not arm_ack.wait(3):raise ValueError("arm_ack_missing")
  if stopped.is_set():raise ValueError("joint_channel_stopped_before_ready")
  write_capture_state(folder,phase="armed",active=True)
  (folder/"armed.json").write_text(json.dumps({"armed":True,"acknowledgement_only":True,"current_state_file":"capture_state.json","scope":"self_plus_bounded_damage" if damage_channel else "self_only","duration_seconds":duration}),encoding="utf8")
  report["manual_capture"]=manual
  if limits:
   timer=ManualCombatWindow(time.monotonic(),battle_seconds=limits["battle_seconds"],wait_seconds=limits["wait_seconds"])
   while not stopped.is_set():
    reason=stop_requested() if stop_requested else False
    if reason:report["host_stop_reason"]=reason;break
    seen=combat_started() or damage_channel.first_boss_damage_monotonic is not None
    reason=timer.step(time.monotonic(),bool(seen))
    if reason:report["host_stop_reason"]=reason;break
    if (settlement_channel is not None and (seen or timer.started is not None)
        and settlement_channel.final_settlement_received(not_before=timer.started)):
     report["host_stop_reason"]="settlement_final_observed";break
    stopped.wait(.1)
   else:report["host_stop_reason"]="agent_stopped"
   report["manual_joint_timing"]={"wait_seconds":limits["wait_seconds"],"battle_seconds":limits["battle_seconds"],"combat_observed":timer.started is not None,"hard_seconds":limits["hard_seconds"]}
  else:report["host_stop_reason"]=wait_capture_window(stopped,duration,stop_requested)
  if manual:write_capture_state(folder,phase="stopping",active=True,reason=report["host_stop_reason"])
  if damage_channel is not None:
   damage_channel.stop()
   if damage_channel.failed:report["agent_error"]=True
  script.exports_sync.stop()
  report["status"]=capture_outcome(report)
  if manual and report["status"]=="finite_self_buff_probe_finished":report["status"]="manual_self_buff_capture_stopped"
  report["events_captured"]=report["buff_property_observations"]>0
  if (settlement_channel is not None and settlement_channel.report.get('enabled')
      and report['status']=='manual_self_buff_capture_stopped'
      and report.get('host_stop_reason') in ('boss_death_observed','boss_boundary_failed','settlement_final_observed')
      and not (postcombat_stop_requested() if postcombat_stop_requested else True)):
   # End combat observations before draining final RPCs or bounded fallback wait.
   if damage_channel is not None:damage_channel.close()
   script.unload();report['script_unloaded']=True
   if postcombat_begin is not None:postcombat_begin(report['host_stop_reason'])
   report['observations_finished_at']=datetime.datetime.now().astimezone().isoformat()
   seconds=config.get('settlement_postcombat_seconds',90)
   write_capture_state(folder,phase='settlement_wait',active=True,reason=report['host_stop_reason'])
   report['settlement_wait_end']=settlement_channel.wait_postcombat(seconds,
       lambda:'session_detached' if report.get('detached_event_observed') else postcombat_stop_requested())
 except Exception as exc:
  if damage_channel is not None:damage_channel._fail("joint_capture_failed:"+str(exc))
  report.update(status="stopped_no_retry",error_type=type(exc).__name__,error=str(exc))
 finally:
  report["events_captured"]=report["buff_property_observations"]>0
  if settlement_channel is not None:
   try:settlement_channel.close()
   except Exception as exc:report['settlement_close_error']=str(exc)
  if damage_channel is not None:
   try:damage_channel.stop()
   except Exception as exc:report["damage_stop_error"]=str(exc)
   try:damage_channel.close()
   except Exception as exc:report["damage_close_error"]=str(exc)
  if script is not None and report['script_unloaded'] is not True:
   try:script.unload();report["script_unloaded"]=True
   except Exception as exc:report["unload_error"]=str(exc)
  if session is not None:
   try:session.detach();report["session_detached"]=True
   except Exception as exc:report["detach_error"]=str(exc)
  if damage_channel is not None:
   try:report["damage_channel"]=damage_channel.finalize(parent_session_detached=report["session_detached"] is True)
   except Exception as exc:report["damage_finalize_error"]=str(exc)
   if damage_channel.failed or any(k in report for k in ("damage_stop_error","damage_close_error","damage_finalize_error")):report["status"]="joint_damage_diagnostic_failed"
  if settlement_channel is not None:
   try:report['settlement_channel']=settlement_channel.finalize(parent_session_detached=report['session_detached'] is True)
   except Exception as exc:report['settlement_finalize_error']=str(exc)
  if report["hook_mounted"] or report.get("hook_start_attempted"):
   report["cleanup_verified"] = report["script_unloaded"] is True and report["session_detached"] is True and (damage_channel is None or (damage_channel.report.get("cleanup_verified") is True and not any(k in report for k in ("damage_close_error","damage_finalize_error"))))
   if not report["cleanup_verified"]:report["status"]="cleanup_unverified_needs_attention"
   if settlement_channel is not None and (not settlement_channel.report.get('cleanup_verified')
       or any(k in report for k in ('settlement_close_error','settlement_finalize_error'))):
    report['cleanup_verified']=False;report['status']='cleanup_unverified_needs_attention'
  inactive=report["script_unloaded"] is True or report["session_detached"] is True or report.get("detached_event_observed") is True
  if inactive or not report["hook_mounted"]:
   report["background_collection_active"]=False
  write_capture_state(folder,phase="finished" if report["status"]!="cleanup_unverified_needs_attention" else "cleanup_unverified",
   active=report["background_collection_active"],reason=report["status"])
  for output in (journal,display_journal,state_journal,boss_journal):
   if output is not None:output.flush();os.fsync(output.fileno());output.close()
  report["finished_at"]=datetime.datetime.now().astimezone().isoformat()
  with (folder/"capture_result.json").open("x",encoding="utf8") as f:json.dump(report,f,ensure_ascii=False,indent=2)
 return report

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument("--config",type=Path,required=True);args=p.parse_args()
 result=run(json.loads(args.config.read_text("utf-8-sig")),args.config.parent)
 print(json.dumps(result,ensure_ascii=True));return 0 if result["status"]=="finite_self_buff_probe_finished" else 2
if __name__=="__main__":raise SystemExit(main())
