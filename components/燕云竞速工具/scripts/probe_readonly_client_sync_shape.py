"""One finite client sync method/queue-shape diagnostic. No event hooks.

Reuses own-avatar identity, image/code anchors, and bounded read lifecycle.
Reads only already-visible own-instance dictionaries and compiled named method
bodies. No server-only property values, heap scan, native calls or retries.
"""
from pathlib import Path
import argparse
import hashlib
import json
import struct
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
from yylogs.runtime_scope import is_supported_pve_sid
import probe_readonly_own_skill_metadata as own
import pve_prototype_readiness as readiness
from verify_pve_client_sync_source import verify as verify_static
from inspect_grey_lua import walk
from probe_readonly_without_debug import execute_once
c, a, w = own.c, own.a, own.w
BASE = ROOT / "logs_research/pve_realtime_skill_source_0356083817_20261025"


def read_verified_body(s, method, spec):
    if method.get("tag") != 0x46:
        return {"status": "method_not_available_as_lua_closure", "type": own.describe(method)}
    count = len(spec["code"])
    if not 1 <= count <= 64 or len(spec["constants"]) > 32:
        raise c.ProbeFailure("client_sync_method_static_bound")
    pointer = int(method["pointer"], 16)
    closure = s.read(pointer, 40)
    if closure[8] != 6:
        raise c.ProbeFailure("client_sync_closure_tag")
    prototype = int.from_bytes(closure[32:40], "little")
    header = s.read(prototype, 72)
    if header[8] != 14:
        raise c.ProbeFailure("client_sync_prototype_tag")
    readiness.verify_engine_evidence()
    meta = readiness.require_materialized(header)
    source = s.string(int.from_bytes(header[64:72], "little"))
    if source != spec["source"]:
        raise c.ProbeFailure("client_sync_method_source_changed")
    metadata = s.read(meta, 32)
    code_pointer = int.from_bytes(metadata[24:32], "little")
    constants_pointer = int.from_bytes(metadata[16:24], "little")
    raw = s.read(code_pointer, count * 4)
    words = list(struct.unpack("<" + "I" * count, raw))
    if words != spec["code"]:
        raise c.ProbeFailure("client_sync_method_words_changed")
    for index, expected in enumerate(spec["constants"]):
        actual = w.scalar(s, c.lua.value(s.read(constants_pointer + 16 * index, 16)))
        if type(actual) is not type(expected) or actual != expected:
            raise c.ProbeFailure("client_sync_method_constants_changed")
    if (s.read(pointer, 40) != closure or s.read(prototype, 72) != header
            or s.read(meta, 32) != metadata or s.read(code_pointer, count * 4) != raw):
        raise c.ProbeFailure("client_sync_method_changed_during_read")
    return {"status": "exact_static_body_matches_not_executed", "source": source,
            "instruction_count": count, "code_sha256": hashlib.sha256(raw).hexdigest(),
            "constants_verified": True, "code_count_from_static_evidence": True,
            "metadata_0x0c_not_interpreted": True, "game_function_called": False}


def shape(s, value):
    if not a.exists(value):
        return {"status": "missing_not_empty", "type": own.describe(value), "payload_read": False}
    if value.get("tag") == 0x49:
        pointer = int(value["pointer"], 16)
        header = s.read(pointer, 40)
        if header[8] != 9:
            raise c.ProbeFailure("client_sync_list_gc_tag")
        count = int.from_bytes(header[16:20], "little")
        if count > 64:
            raise c.ProbeFailure("client_sync_list_count_bound")
        if s.read(pointer, 40) != header:
            raise c.ProbeFailure("client_sync_list_header_changed")
        return {"status": "client_list_header_only", "item_count_observed": count,
                "payload_read": False, "all_events_retained": False}
    if value.get("type") != "table":
        return {"status": "unsupported_container_not_expanded", "type": own.describe(value), "payload_read": False}
    header = s.table(int(value["pointer"], 16))
    if header["alimit"] > 64 or header["lognodes"] > 6:
        raise c.ProbeFailure("client_sync_queue_header_bound")
    if s.table(int(value["pointer"], 16)) != header:
        raise c.ProbeFailure("client_sync_queue_header_changed")
    return {"status": "lua_table_header_only", "array_limit_not_event_count": header["alimit"],
            "hash_capacity_not_event_count": 1 << header["lognodes"],
            "payload_read": False, "all_events_retained": False}


def inspect_context(s, ctx):
    seed = ctx["seed"]
    space = a.optional(s, ctx["game_globals"], "space", seed)
    if not a.exists(space):
        return {"status": "no_current_scene", "skill_capture_ready": False}
    sid = w.scalar(s, a.optional(s, space, "dungeon_sid", seed))
    if type(sid) is not int or not is_supported_pve_sid(sid):
        return {"status": "outside_previously_verified_pve", "dungeon_sid": sid, "skill_capture_ready": False}
    scene = w.scalar(s, a.optional(s, space, "_space_id", seed))
    if not isinstance(scene, str) or not scene:
        raise c.ProbeFailure("client_sync_scene_identity_missing")
    package = s.lookup(ctx["globals"], "package", seed)
    loaded = a.optional(s, package, "loaded", seed)
    result = {"status": "client_sync_diagnostic_not_event_capture", "dungeon_sid": sid,
              "scene_id": scene, "own_entity_id": ctx["entity_id"], "methods": [],
              "queue": {}, "skill_capture_ready": False, "combat_payload_read": False}
    specs = [
        ("hexm.client.entities.local.common_members.sync_base", "SyncBase", "__init_component__",
         "static/sync_queue/hexm__client__entities__local__common_members__sync_base.json", "main.0"),
        ("hexm.client.entities.local.sync.common.sync_harmtext", "SyncHarmtext", "harmtext",
         "static/harmtext/hexm__client__entities__local__sync__common__sync_harmtext.json", "main.0"),
        ("hexm.client.entities.local.sync.common.sync_behit", "SyncBehit", "behit",
         "static/sync_queue/hexm__client__entities__local__sync__common__sync_behit.json", "main.0"),
        ("hexm.common.property_define.common_prop.sync_event_data", "SyncEventData", "on_sync_event_start",
         "static/sync_properties/hexm__common__property_define__common_prop__sync_event_data.json", "main.3"),
    ]
    for module_name, class_name, method_name, file_name, path in specs:
        module = a.optional(s, loaded, module_name, seed)
        klass = a.optional(s, module, class_name, seed)
        method = a.optional(s, klass, method_name, seed)
        spec = next(proto for proto in walk(json.loads((BASE / file_name).read_text(encoding="utf-8"))["chunk"]) if proto["path"] == path)
        body = read_verified_body(s, method, spec)
        if a.optional(s, klass, method_name, seed) != method:
            raise c.ProbeFailure("client_sync_method_binding_changed")
        result["methods"].append({"module": module_name, "class": class_name, "method": method_name, "body": body})
    queue = a.optional(s, ctx["player"], "_sync_event_stack", seed)
    result["queue"] = shape(s, queue)
    result["queue"]["source"] = "G.main_player._sync_event_stack"
    if a.optional(s, ctx["player"], "_sync_event_stack", seed) != queue:
        raise c.ProbeFailure("client_sync_queue_binding_changed")
    if (a.optional(s, ctx["game_globals"], "space", seed) != space
            or w.scalar(s, a.optional(s, space, "_space_id", seed)) != scene
            or w.scalar(s, a.optional(s, space, "dungeon_sid", seed)) != sid):
        raise c.ProbeFailure("client_sync_scene_changed")
    for label in ("player", "server_player"):
        if w.scalar(s, a.optional(s, ctx[label], "id", seed)) != ctx["entity_id"]:
            raise c.ProbeFailure("client_sync_own_actor_changed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--game-root", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError("Original probe evidence must not be overwritten")
    config = json.loads((args.out.parent / "launch_config.json").read_text(encoding="utf-8-sig"))
    if config.get("inspect_client_sync_shapes") is not True or not verify_static()["passed"]:
        raise ValueError("explicit_client_sync_diagnostic_prerequisite")
    pe = c.common.PE(Path(args.game_root) / "Engine/Binaries/Win64r/yysls.exe")
    plan = own.identity.load_plan()
    def inspect(session, ctx):
        result = inspect_context(session, ctx)
        if config.get("inspect_current_npc_queue_headers") is True and result.get("status") == "client_sync_diagnostic_not_event_capture":
            from pve_client_sync_snapshots import sample
            result["current_scene_queue_headers"] = sample(
                session, ctx, expected_scene=result["scene_id"], expected_sid=result["dungeon_sid"], payload=False)
        return result
    report = execute_once(args.pid, args.game_root,
        probe_fn=lambda pid, root: own.collect(pid, root, pe, config, plan, inspector=inspect))
    report["scope"] = "One own-account PVE client method/code identity and queue header check; not events, no retry, no game calls."
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({"status": report["status"], "skill_capture_ready": False}))
    return 0 if report["status"] == own.SUCCESS else 2


if __name__ == "__main__":
    raise SystemExit(main())
