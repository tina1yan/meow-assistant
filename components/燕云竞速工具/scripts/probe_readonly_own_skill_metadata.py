"""One-shot own-avatar property METADATA diagnostic, not damage collection.

No server-only property payloads, native payload/offset guesses, target getter
calls, hooks, injection, privilege enabling, scanning, or retries. Runtime
identity and scene guards are mandatory. Static proof is only a prerequisite.
"""
from pathlib import Path
import argparse
import hashlib
import json
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
from yylogs.runtime_scope import is_supported_pve_sid
import verify_postpatch_pve_identity as identity
import inspect_readonly_pve_attribution as a
import watch_readonly_pve_cache as w
from probe_readonly_without_debug import execute_once
from verify_pve_combat_stat_schema import verify, verify_parent

c = identity.c
KEYS = ("combat_stat_data", "own_combat_stat", "own_skill_detail",
        "own_combat_stat_detail", "own_skill_counter")
MAX_CLASSES = 16
MAX_BYTES = 131072
MAX_CALLS = 2048
MAX_SECONDS = 6
SUCCESS = "own_skill_metadata_observed_not_skill_capture"


def describe(value):
    result = {"type": value.get("type"), "tag": value.get("tag")}
    if value.get("type") in ("integer", "number", "boolean"):
        result["value"] = value.get("value")
    return result


def read_class_metadata(s, obj, seed):
    """Exact known class layout only. Never read any property payload."""
    if obj.get("tag") != 0x4c:
        raise c.ProbeFailure("skill_schema_expected_own_instance")
    address = int(obj["pointer"], 16)
    head = s.read(address, 48)
    if head[8] != 12 or head[24] != 0x4b or head[40] != 0x5a:
        raise c.ProbeFailure("skill_schema_instance_layout")
    klass = int.from_bytes(head[16:24], "little")
    seen = set()
    rows = []
    for _ in range(MAX_CLASSES):
        if klass in seen:
            raise c.ProbeFailure("skill_schema_class_cycle")
        seen.add(klass)
        raw = s.read(klass, 160)
        if raw[8] != 11 or raw[64] != 0x5a:
            raise c.ProbeFailure("skill_schema_class_layout")
        name = c.lua.value(raw[24:40])
        if name.get("type") != "string":
            raise c.ProbeFailure("skill_schema_class_name_type")
        row = {"class_name": w.scalar(s, name), "metadata": {}}
        table = int.from_bytes(raw[56:64], "little")
        for key in ("__property_all__", "__property_flag__"):
            container = s.map_lookup(table, key, seed)
            part = {"container_type": describe(container), "named": {}}
            if a.exists(container):
                if container.get("type") != "table" and container.get("tag") not in (0x4a, 0x5a):
                    raise c.ProbeFailure("skill_schema_unsupported_metadata_container")
                for field in KEYS:
                    part["named"][field] = describe(a.optional(s, container, field, seed))
            row["metadata"][key] = part
        if s.read(klass, 160) != raw:
            raise c.ProbeFailure("skill_schema_class_changed")
        rows.append(row)
        parent = c.lua.value(raw[40:56])
        if parent.get("type") == "nil":
            break
        if parent.get("tag") != 0x4b:
            raise c.ProbeFailure("skill_schema_base_type")
        klass = int(parent["pointer"], 16)
    else:
        raise c.ProbeFailure("skill_schema_class_bound")
    if s.read(address, 48) != head:
        raise c.ProbeFailure("skill_schema_instance_changed")
    return {"class_chain": rows, "property_payloads_read": False,
            "native_payload_followed": False, "runtime_damage_schema_verified": False}


def inspect_context(s, ctx):
    seed = ctx["seed"]
    space = a.optional(s, ctx["game_globals"], "space", seed)
    if not a.exists(space):
        return {"status": "no_current_scene_no_metadata_read", "skill_capture_ready": False}
    sid = w.scalar(s, a.optional(s, space, "dungeon_sid", seed))
    if type(sid) is not int or not is_supported_pve_sid(sid):
        return {"status": "outside_previously_verified_pve_scope_no_metadata_read",
                "dungeon_sid": sid, "skill_capture_ready": False}
    scene_id = a.optional(s, space, "_space_id", seed)
    if scene_id.get("type") != "string":
        raise c.ProbeFailure("skill_schema_scene_id_unavailable")
    scene = w.scalar(s, scene_id)
    result = {"status": "metadata_only_not_skill_data", "dungeon_sid": sid,
              "scene_id": scene, "own_entity_id": ctx["entity_id"],
              "account": None, "numeric_account_id_verified": False,
              "target_lock_required": False, "actors": {}, "skill_capture_ready": False}
    for label in ("player", "server_player"):
        result["actors"][label] = read_class_metadata(s, ctx[label], seed)
    # Never promote a descriptor or flag to live skill events.
    if a.optional(s, ctx["game_globals"], "space", seed) != space:
        raise c.ProbeFailure("skill_schema_scene_changed")
    if w.scalar(s, a.optional(s, space, "_space_id", seed)) != scene:
        raise c.ProbeFailure("skill_schema_scene_identity_changed")
    if w.scalar(s, a.optional(s, space, "dungeon_sid", seed)) != sid:
        raise c.ProbeFailure("skill_schema_dungeon_changed")
    for label in ("player", "server_player"):
        if w.scalar(s, a.optional(s, ctx[label], "id", seed)) != ctx["entity_id"]:
            raise c.ProbeFailure("skill_schema_own_actor_changed")
    return result


class Session(c.PveSession):
    def __init__(self, *args):
        super().__init__(*args)
        self.deadline = time.monotonic() + MAX_SECONDS

    def read(self, address, size):
        if time.monotonic() >= self.deadline:
            raise c.ProbeFailure("skill_metadata_deadline")
        if self.report["read_calls_attempted"] >= MAX_CALLS or self.report["requested_bytes"] + size > MAX_BYTES:
            raise c.ProbeFailure("skill_metadata_budget")
        return super().read(address, size)


def collect(pid, root, pe, config, plan, api=None, inspector=None, on_verified=None):
    report = dict(pid=pid, timestamp=w.now(), status="preflight", read_calls_attempted=0,
                  requested_bytes=0, bytes_transferred=0, handle_closed=None,
                  maximum_read_bytes=MAX_BYTES, maximum_read_calls=MAX_CALLS,
                  maximum_seconds=MAX_SECONDS, target_writes=False, injection_or_hook=False,
                  game_function_calls=False, heap_scan=False, automatic_retry=False,
                  combat_payload_read=False, old_heap_pointers_reused=False,
                  full_encounter_recording_ready=False)
    handle = None
    try:
        if (config.get("inspect_own_skill_metadata") is not True or pid != config["game_pid"]
                or hashlib.sha256(pe.data).hexdigest() != plan["selected_image_sha256"]):
            raise c.ProbeFailure("skill_metadata_config_or_image")
        api = api or c.common.ExactWindowsReadOnly()
        handle = c.playerloc.attach(pid, root, pe, api, report)
        if identity.creation_ticks(api, handle) != config["game_creation_native_utc_ticks"]:
            raise c.ProbeFailure("skill_metadata_process_creation_changed")
        image = api.image_path(handle)
        if c.common.ntpath.normcase(c.common.ntpath.normpath(image)) != c.common.ntpath.normcase(c.common.ntpath.normpath(str(pe.path))):
            raise c.ProbeFailure("skill_metadata_image_path")
        base = api.main_module(handle, image)
        session = Session(api, handle, report)
        if c.playerloc.parse_pe_header(session.read(base, 4096))["page_sha256"] != c.common.EXPECTED_HEADER_SHA:
            raise c.ProbeFailure("skill_metadata_image_header")
        report["live_code_anchors"] = identity.verify_live_anchors(session, base, plan)
        ctx = w.inspect_current(session, base, pe, None if config.get("dynamic_own_entity") is True else config.get("expected_entity_id", a.EXPECTED_ENTITY))
        report["context"] = (inspector or inspect_context)(session, ctx)
        if on_verified is not None:
            report["live_watch"] = on_verified(api, handle, base, pe, ctx, report)
        if identity.creation_ticks(api, handle) != config["game_creation_native_utc_ticks"]:
            raise c.ProbeFailure("skill_metadata_process_changed_during_read")
        report["status"] = SUCCESS
    except c.ProbeFailure as error:
        report.update(status="stopped_on_failure", failed_operation=error.operation,
                      win32_error=error.code, error_detail=error.detail)
        nested = getattr(error, "boundary_preflight", None)
        if isinstance(nested, dict):report["boundary_preflight_failure"] = dict(nested)
        damage = getattr(error, "damage_preflight", None)
        if isinstance(damage, dict):report["damage_preflight_failure"] = dict(damage)
    except Exception as error:
        report.update(status="unexpected_error_no_retry", error_type=type(error).__name__, error_detail=str(error))
    finally:
        if handle is not None:
            try:
                api.close(handle)
                report["handle_closed"] = True
            except Exception as error:
                report.update(status="stopped_on_failure", handle_close_error=str(error))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--game-root", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError("Original probe evidence must not be overwritten")
    config = json.loads((args.out.parent / "launch_config.json").read_text(encoding="utf-8-sig"))
    proof, parent = verify(), verify_parent()
    if not proof["passed"] or not parent["passed"]:
        raise ValueError("offline static prerequisite failed")
    pe = c.common.PE(Path(args.game_root) / "Engine/Binaries/Win64r/yysls.exe")
    plan = identity.load_plan()
    report = execute_once(args.pid, args.game_root,
                          probe_fn=lambda pid, root: collect(pid, root, pe, config, plan))
    report["scope"] = "One bounded own-avatar PVE metadata check; no damage payload, no server-only access, no game function calls, no retry."
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({"status": report["status"], "skill_capture_ready": False}, ensure_ascii=False))
    return 0 if report["status"] == SUCCESS else 2


if __name__ == "__main__":
    raise SystemExit(main())
