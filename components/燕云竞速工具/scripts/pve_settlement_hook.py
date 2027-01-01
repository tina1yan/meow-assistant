"""Natural statistic callback observation; no game access on import."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "logs_research/npc_settlement_chain_20261024/hexm__client__entities__server__player_avatar_members__imp_dungeon.json"
EVIDENCE_SHA = "d0f238c37340bb26b9644d8bb2f34eb0983ec94457e902beecfa16bbf264de42"
SKILLS = (23700043, 20901210, 23700033, 2050310511)


def snapshot_actor(row, own_entity_id):
    """Legacy rows are own-only; new natural callbacks retain their actor PID."""
    if 'actor_entity_id' not in row and 'actor_identity_verified' not in row:
        return own_entity_id
    actor = row.get('actor_entity_id')
    if (not isinstance(actor, str) or not actor.strip() or len(actor) > 128
            or any(ord(c) < 32 or ord(c) == 127 for c in actor)
            or row.get('actor_identity_verified') is not True):
        raise ValueError('settlement_actor_identity')
    return actor


def callback_spec():
    """Pin exact binding and dispatch sites, not the entire RPC semantics."""
    from verify_pve_behit_positional_contract import binding, mapping
    raw = EVIDENCE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != EVIDENCE_SHA:
        raise ValueError("settlement_callback_evidence_changed")
    root = json.loads(raw)["chunk"]
    spec = root["protos"][33]
    if (spec["path"] != "main.33" or spec["params"] != 2
            or not binding(root, "main.33", "rpc_dungeon_show_statistic", mapping())):
        raise ValueError("settlement_callback_binding")
    if spec["constants"][:9] != ["_dungeon_combat_stat_data", "get", "stat_type",
            "STAT_TICK", "gui_dispatcher", "dispatch", "E_DUNGEON_TICK_SHOW_COMBAT_STATISTIC",
            "STAT_DETAIL", "E_DUNGEON_SHOW_COMBAT_STATISTIC"]:
        raise ValueError("settlement_dispatch_keys")
    if spec["code"][:22] != [16777240, 16875810, 66051, 33751378, 50332044,
            196935, 2147484358, 67174796, 84115874, 100795020, 66304,
            17039826, 2147491014, 117440908, 196935, 2147484358, 67174796,
            84115874, 134349452, 66304, 17039826, 2147489862]:
        raise ValueError("settlement_dispatch_operands")
    if spec["code"][60:71] != [67175052, 84247202, 218235788, 132127,
            68027416, 17007778, 492931, 2147485185, 33817810, 151979032, 17040082]:
        raise ValueError("settlement_end_dispatch_operands")
    return spec


def resolve_callback(s, actor, seed, base, image_size):
    """Instance maps contain own fields; methods may live on the actual class."""
    import probe_readonly_buff_dispatcher_helpers as helpers
    m = helpers.m
    value = m.a.optional(s, actor, "rpc_dungeon_show_statistic", seed)
    if m.a.exists(value):
        return value
    if actor.get("tag") != 0x4c:
        raise ValueError("settlement_callback_actor_layout")
    address = int(actor["pointer"], 16)
    head = s.read(address, 48)
    if head[8] != 12 or head[24] != 0x4b or head[40] != 0x5a:
        raise ValueError("settlement_callback_actor_header")
    klass = {"tag": 0x4b, "type": "custom_class", "pointer": hex(int.from_bytes(head[16:24], "little"))}
    previous, previous_limit = m.t.METHOD, m.t.MAX_CLASSES
    m.t.METHOD, m.t.MAX_CLASSES = "rpc_dungeon_show_statistic", 16
    try:
        chain = m.t.class_method_chain(s, klass, seed, base, image_size)
    finally:
        m.t.METHOD, m.t.MAX_CLASSES = previous, previous_limit
    value = chain.pop("method", {"type": "missing"})
    s.report["settlement_callback_binding"] = chain
    if s.read(address, 48) != head:
        raise ValueError("settlement_callback_actor_changed")
    return value


def inspect_context(s, ctx, pe, decoder):
    import probe_readonly_buff_dispatcher_helpers as helpers
    import pve_damage_receiver_identity as receiver
    import capture_pve_damage_entry as damage
    m = helpers.m
    native = helpers.inspect_context(s, ctx, pe, decoder)
    base = s.api.main_module(s.handle, str(pe.path))
    receiver.readiness.verify_live_engine(s, base)
    for anchor in receiver.verify_frame_evidence():
        if hashlib.sha256(s.read(base + anchor["rva"], anchor["size"])).hexdigest() != anchor["sha256"]:
            raise ValueError("settlement_live_frame_code_changed")
    gui = m.a.optional(s, ctx["game_globals"], "gui_dispatcher", ctx["seed"])
    if gui.get("tag") != 0x4c:
        raise ValueError("settlement_gui_dispatcher_layout")
    head = s.read(int(gui["pointer"], 16), 48)
    if head[8] != 12 or head[24] != 0x4b or head[40] != 0x5a:
        raise ValueError("settlement_gui_dispatcher_header")
    klass = {"tag": 0x4b, "type": "custom_class", "pointer": hex(int.from_bytes(head[16:24], "little"))}
    method = m.inspect_method(s, klass, ctx["seed"], base, pe, decoder)
    sample = native["classes"]["native_dispatcher"]["code_sample"]
    if method.get("identity") != native["classes"]["native_dispatcher"]["identity"]:
        raise ValueError("settlement_gui_dispatch_entry_changed")
    value = resolve_callback(s, ctx["server_player"], ctx["seed"], base, pe.image_size)
    s.report["settlement_callback_value"] = {k: value.get(k) for k in ("type", "tag")}
    spec = callback_spec()
    try:
        body = receiver.verify_body(s, value, spec)
    except damage.own.c.ProbeFailure as exc:
        if exc.operation != "prototype_metadata_unmaterialized":
            raise
        body = receiver.pending_body(s, value, spec)
    body["closure"] = value["pointer"]
    _, sid, scene = damage.capture_scope.scene(s, ctx)
    types = m.w.load_stat_types(s, ctx["globals"], ctx["seed"])
    events = []
    for pc, name, mode in ((11, "E_DUNGEON_TICK_SHOW_COMBAT_STATISTIC", "STAT_TICK"),
                            (20, "E_DUNGEON_SHOW_COMBAT_STATISTIC", "STAT_DETAIL"),
                            (70, "E_DUNGEON_END_STATISTIC", "STAT_JIESUAN")):
        # Identity comes from the exact callback body/callsite and equality of
        # the actual caller/callee event slots, not a guessed module backing.
        events.append({"pc": pc, "event": name, "stat_type": types[mode], "mode": mode})
    if (damage.capture_scope.scene(s, ctx)[1:] != (sid, scene)
            or m.a.optional(s, ctx["game_globals"], "gui_dispatcher", ctx["seed"]) != gui
            or s.read(int(gui["pointer"], 16), 48) != head
            or resolve_callback(s, ctx["server_player"], ctx["seed"], base, pe.image_size) != value):
        raise ValueError("settlement_preflight_binding_changed")
    return {**native["callback_diagnostic_context"], "scene_id": scene, "dungeon_sid": sid,
        "gui_dispatcher": gui["pointer"], "server_player": ctx["server_player"]["pointer"],
        "rva": int(sample["rva"], 16), "expected_prefix": sample["code_hex"][:64],
        "receiver_binding": {"routes": [{"method": "rpc_dungeon_show_statistic", **body}]},
        "events": events, "max_callbacks": 2000000, "max_records": 128,
        "max_snapshot_bytes": 262144, "agent_deadline_ms": 122000,
        "included_in_damage": False, "game_function_called": False}


def accept_snapshot(row, scope, expected_sequence):
    """Validate the fixed schema before persisting cumulative amounts."""
    import math
    source = row.get('source') if isinstance(row, dict) else None
    panel_row = source == 'natural_damage_statistic_panel'
    allowed_events = (scope['events'] if panel_row or not scope.get('panel_mode')
                      else scope.get('rpc_events', []))
    source_allowed = ((panel_row and scope.get('panel_mode')) or
                      (source == 'natural_rpc_dungeon_show_statistic'
                       and (not scope.get('panel_mode') or scope.get('rpc_receiver_binding'))))
    if (not isinstance(row, dict) or row.get("kind") != "settlement_stat_snapshot"
            or type(row.get("sequence")) is not int or row["sequence"] != expected_sequence
            or row.get("own_entity_id") != scope["own_entity_id"]
            or row.get("scene") != {k: scope[k] for k in ("scene_id", "dungeon_sid")}
            or row.get("included_in_damage") is not False
            or row.get("fight_link_verified") is not False
            or row.get("timestamp_kind") != "callback_observed_not_hit_time"
            or row.get("event") not in allowed_events
            or row.get("receiver_identity_verified") is not True
            or not source_allowed):
        raise ValueError("settlement_snapshot_scope_or_sequence")
    def number(value):
        return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 9007199254740991
    if not number(row.get("observed_unix_ms")):
        raise ValueError("settlement_snapshot_clock")
    if row.get("duration_candidate") is not None and not number(row["duration_candidate"]):
        raise ValueError("settlement_snapshot_duration")
    skills = row.get("skills")
    if not isinstance(skills, list) or len(skills) > 512:
        raise ValueError("settlement_snapshot_skill_bound")
    seen = set()
    for skill in skills:
        if (not isinstance(skill, dict) or set(skill) != {"skill_id", "damage"}
                or type(skill["skill_id"]) is not int or not 0 < skill["skill_id"] <= 9007199254740991
                or skill["skill_id"] in seen or not number(skill["damage"])):
            raise ValueError("settlement_snapshot_amount_or_duplicate")
        seen.add(skill["skill_id"])
    if row.get("settlement_skills") != [x for x in skills if x["skill_id"] in SKILLS]:
        raise ValueError("settlement_snapshot_allowlist")
    if panel_row and (row.get('panel_identity_verified') is not True
            or row.get('statistic_type') != scope['panel_types']['DAMAGE_TYPE']
            or type(row.get('statistic_type')) is not int
            or not number(row.get('total_damage_candidate'))):
        raise ValueError('settlement_panel_identity_or_mode')
    snapshot_actor(row, scope['own_entity_id'])
    result = {key: row[key] for key in ("kind", "sequence", "own_entity_id", "scene",
        "included_in_damage", "fight_link_verified", "timestamp_kind", "event",
        "receiver_identity_verified", "source", "observed_unix_ms", "duration_candidate",
        "skills", "settlement_skills")}
    if panel_row:
        result.update({key: row[key] for key in ('panel_identity_verified', 'statistic_type',
                                               'total_damage_candidate')})
    if 'actor_entity_id' in row:
        result.update(actor_entity_id=row['actor_entity_id'], actor_identity_verified=True)
    return result


def agent_source(scope):
    source = (ROOT / "scripts/pve_settlement_hook.js").read_text("utf-8")
    support = (ROOT / "scripts/pve_damage_receiver_context.js").read_text("utf-8")
    # Reuse the existing natural-body validator, not its damage receiver.
    panel = (ROOT / 'scripts/pve_settlement_panel.js').read_text('utf-8') if scope.get('panel_mode') else ''
    return source.replace("__CONFIG__", json.dumps(scope)) + "\n" + support[:support.index("\nfunction receiverContext(")] + '\n' + panel


def accept_schema(row, scope):
    if not isinstance(row, dict):
        raise ValueError('settlement_schema_diagnostic_invalid')
    fields = row.get("fields")
    keys = {"data", "combat_stat", "own", "statistic", "time_cost",
            "combat_stat_detail", "own_skill_counter", "own_skill_detail"}
    if (row.get("kind") != "settlement_schema_diagnostic"
            or row.get("own_entity_id") != scope["own_entity_id"]
            or row.get("scene") != {k: scope[k] for k in ("scene_id", "dungeon_sid")}
            or row.get("event") not in scope["events"] + scope.get('rpc_events', [])
            or row.get("included_in_damage") is not False
            or row.get("raw_payload_exported") is not False
            or not isinstance(fields, dict) or set(fields) != keys
            or any(v is not None and (type(v) is not int or not 0 <= v <= 255) for v in fields.values())):
        raise ValueError("settlement_schema_diagnostic_invalid")
    return {k: row[k] for k in ("kind", "event", "own_entity_id", "scene", "fields",
                               "included_in_damage", "raw_payload_exported")}


def capture(outdir, *, ready=False, seconds=120, panel=False):
    """Run only after separate readiness confirmation, once, at most 120 s."""
    if ready is not True:
        raise ValueError("explicit_user_ready_required_no_attach")
    if type(seconds) is not int or not 1 <= seconds <= 120:
        raise ValueError("finite_window_1_to_120_seconds")
    if type(panel) is not bool:
        raise ValueError('panel_mode_boolean_required')
    callback_spec()
    import sys
    import threading
    import capture_pve_damage_entry as damage
    import probe_readonly_buff_dispatcher_helpers as helpers
    from run_yylogs_manual_capture import discover_game
    from yylogs.manual_recording import atomic_json
    folder = Path(outdir).resolve()
    if folder.parent != (ROOT / "logs_research/settlement_damage_20261029").resolve():
        raise ValueError("new_direct_evidence_folder_required")
    folder.mkdir(exist_ok=False)
    report = {"status": "preflight", "hook_mounted": False, "script_unloaded": None,
        "session_detached": None, "included_in_damage": False, "damage_accounting_fixed": False,
        "snapshots": 0, "automatic_retry": False, "game_function_called": False,
        "collector_privilege_enable_requested": False, "frida_internal_privilege_behavior_audited": False,
        "gameplay_fields_modified": False, "background_collection_active": False}
    session = script = None
    stopped = threading.Event()
    try:
        config = {**discover_game(), "inspect_own_skill_metadata": True, "dynamic_own_entity": True}
        atomic_json(folder / "launch_config.json", config)
        pe = damage.own.c.common.PE(Path(config["game_root"]) / "Engine/Binaries/Win64r/yysls.exe")
        plan = damage.own.identity.load_plan()
        original = damage.own.Session
        damage.own.Session = damage.native.GuardedSession
        try:
            preflight = damage.native.execute_once(config["game_pid"], config["game_root"],
                probe_fn=lambda pid, root: damage.own.collect(pid, root, pe, config, plan,
                    api=damage.native.CodeAPI(), inspector=lambda s, ctx: (
                        __import__('pve_settlement_panel').inspect_panel_context if panel else inspect_context)(
                        s, ctx, pe, helpers.m.c.common.make_decoder())))
        finally:
            damage.own.Session = original
        atomic_json(folder / "preflight.json", preflight)
        if preflight.get("status") != damage.own.SUCCESS or preflight["game_probe"].get("handle_closed") is not True:
            raise ValueError("settlement_preflight_failed_no_attach")
        scope = preflight["game_probe"]["context"]
        scope["agent_deadline_ms"] = (seconds + 2) * 1000
        atomic_json(folder / "hook_scope.json", scope)
        source = agent_source(scope)
        sys.path.insert(0, str(ROOT / ".tools/capture_dependencies"))
        import frida
        report["frida_version"] = frida.__version__
        with (folder / "hook_events.jsonl").open("x", encoding="utf-8", buffering=1) as journal:
            def message(msg, binary):
                try:
                    if binary or msg.get("type") != "send":
                        raise ValueError("settlement_agent_transport_error")
                    payload = msg["payload"]
                    kind = payload.get("kind")
                    if kind == "settlement_stat_snapshot":
                        payload = accept_snapshot(payload, scope, report["snapshots"] + 1)
                        report["snapshots"] += 1
                        actor = snapshot_actor(payload, scope['own_entity_id'])
                        counts = report.setdefault('actor_snapshot_counts', {})
                        counts[actor] = counts.get(actor, 0) + 1
                    elif kind == "settlement_schema_diagnostic":
                        if report.get("schema_diagnostics", 0) >= 8:
                            raise ValueError("settlement_schema_diagnostic_bound")
                        payload = accept_schema(payload, scope)
                        report["schema_diagnostics"] = report.get("schema_diagnostics", 0) + 1
                    elif kind not in ("ready", "armed", "stopped", "receiver_body_verified", "diagnostic_error"):
                        raise ValueError("settlement_agent_message_kind")
                    journal.write(json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n")
                    if kind in ("stopped", "diagnostic_error"):
                        report[kind] = payload
                        stopped.set()
                except Exception as exc:
                    report["message_error"] = str(exc)
                    stopped.set()
            session = frida.get_local_device().attach(config["game_pid"])
            report["session_detached"] = False
            session.on("detached", lambda *args: stopped.set())
            try:
                script = session.create_script(source, name="yylogs-actor-natural-settlement")
                script.on("message", message)
                script.load()
                report["script_unloaded"] = False
                script.exports_sync.start()
                report["hook_mounted"] = True
                report["target_entry_routing_modified"] = True
                script.exports_sync.arm()
                atomic_json(folder / "attach_ready.json", report)
                import time
                deadline = time.monotonic() + seconds
                while not stopped.is_set() and time.monotonic() < deadline:
                    if (folder / "stop.request").exists():
                        report["operator_stop_received"] = True
                        break
                    stopped.wait(min(0.1, max(0, deadline - time.monotonic())))
                script.exports_sync.stop()
            finally:
                # Keep the journal open until callbacks have been unloaded.
                if script is not None:
                    script.unload()
                    report["script_unloaded"] = True
            report["status"] = "natural_callback_window_finished_unverified"
            if report.get("message_error") or report.get("diagnostic_error"):
                report["status"] = "diagnostic_error_no_accounting"
    except Exception as exc:
        report.update(status="stopped_no_retry", error_type=type(exc).__name__, error=str(exc))
    finally:
        if script is not None and report["script_unloaded"] is not True:
            try:
                script.unload()
                report["script_unloaded"] = True
            except Exception as exc:
                report["unload_error"] = str(exc)
        if session is not None:
            try:
                session.detach()
                report["session_detached"] = True
            except Exception as exc:
                report["detach_error"] = str(exc)
        if session is not None and script is None:
            report["script_unloaded"] = True
        if session is not None and not (report["script_unloaded"] is True and report["session_detached"] is True):
            report["status"] = "cleanup_unverified_needs_attention"
        atomic_json(folder / "capture_result.json", report)
    return report


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outdir")
    parser.add_argument("--ready", action="store_true")
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument('--panel', action='store_true', help='Observe only the verified natural own-player UI boundary')
    args = parser.parse_args(argv)
    if not args.ready:
        parser.error("Arrange a natural in-game detail callback with the user; --ready required")
    result = capture(args.outdir, ready=True, seconds=args.seconds, panel=args.panel)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "natural_callback_window_finished_unverified" else 2


if __name__ == "__main__":
    raise SystemExit(main())
