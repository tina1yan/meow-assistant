"""Bounded existing client sync queues; raw diagnostic snapshots, NOT hits.

Uses only own-avatar/current-scene NPC dictionaries already present locally.
No enabling cache, invoking functions, hooks, injection or server-only values.
"""
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
from yylogs.runtime_scope import is_supported_pve_sid
import probe_readonly_client_sync_shape as diagnostic
import pve_unlocked_candidates as candidates
import watch_readonly_pve_target_buffs as classes
c, a, w = diagnostic.c, diagnostic.a, diagnostic.w
MAX_ACTORS = 7
MAX_ITEMS = 32
MAX_DEPTH = 3
MAX_NODES = 64
MAX_SCALARS = 128
MAX_FIELDS = 32


def rows(s, value):
    """Known list/dict/table layout, read twice. Never recurse instances."""
    if not a.exists(value): return None
    pointer = int(value["pointer"], 16)
    tag = value.get("tag")
    if tag == 0x49:
        head = s.read(pointer, 40)
        count = int.from_bytes(head[16:20], "little")
        if head[8] != 9 or count > MAX_ITEMS:
            raise c.ProbeFailure("sync_snapshot_list_bound")
        start = int.from_bytes(head[24:32], "little")
        raw = s.read(start, count * 16) if count else b""
        result = [(i + 1, c.lua.value(raw[i * 16:i * 16 + 16])) for i in range(count)]
        size = 40
    elif tag == 0x4a or value.get("type") == "table":
        if tag == 0x4a:
            head = s.read(pointer, 40)
            if head[8] != 10 or head[20] > 6:
                raise c.ProbeFailure("sync_snapshot_dict_bound")
            count = 1 << head[20]
            start = int.from_bytes(head[24:32], "little")
            size = 40
            result = []
        else:
            head = s.read(pointer, 64)
            header = s.table(pointer)
            if header["alimit"] > MAX_ITEMS or header["lognodes"] > 6:
                raise c.ProbeFailure("sync_snapshot_table_bound")
            count = 1 << header["lognodes"]
            start = header["nodes"]
            size = 64
            result = []
            if header["alimit"]:
                array = s.read(header["array"], header["alimit"] * 16)
                for i in range(header["alimit"]):
                    item = c.lua.value(array[i * 16:i * 16 + 16])
                    if item["type"] != "nil": result.append((i + 1, item))
                if s.read(header["array"], len(array)) != array:
                    raise c.ProbeFailure("sync_snapshot_array_changed")
        if count > MAX_NODES: raise c.ProbeFailure("sync_snapshot_node_bound")
        raw = s.read(start, count * 24)
        for i in range(count):
            node = raw[i * 24:i * 24 + 24]
            item = c.lua.value(node)
            if item["type"] == "nil": continue
            if node[9] not in (0x44, 0x54, 3):
                raise c.ProbeFailure("sync_snapshot_key_type")
            key = w.scalar(s, c.lua.value(node[16:24] + bytes([node[9]]) + bytes(7)))
            result.append((key, item))
            if len(result) > MAX_FIELDS:
                raise c.ProbeFailure("sync_snapshot_field_bound")
    else:
        return None
    if s.read(pointer, size) != head or (raw and s.read(start, len(raw)) != raw):
        raise c.ProbeFailure("sync_snapshot_container_changed")
    return result


def snapshot(s, value, *, depth=0, active=None, budget=None):
    if active is None: active = set()
    if budget is None: budget = [MAX_SCALARS]
    if depth > MAX_DEPTH: raise c.ProbeFailure("sync_snapshot_depth")
    if value.get("type") in ("nil", "missing"):
        return {"status": "unavailable_not_zero", "type": value["type"]}
    if value.get("type") in ("integer", "number", "boolean", "string"):
        budget[0] -= 1
        if budget[0] < 0: raise c.ProbeFailure("sync_snapshot_scalar_bound")
        return {"type": value["type"], "value": w.scalar(s, value)}
    if value.get("tag") not in (0x49, 0x4a) and value.get("type") != "table":
        return {"status": "unexpanded_not_damage", "type": diagnostic.own.describe(value)}
    pointer = int(value["pointer"], 16)
    if pointer in active: raise c.ProbeFailure("sync_snapshot_cycle")
    active.add(pointer)
    try:
        entries = rows(s, value)
        return {"kind": "raw_client_container", "entries": [
            {"key": key, "value": snapshot(s, item, depth=depth + 1, active=active, budget=budget)}
            for key, item in entries], "is_hit_event": False}
    finally:
        active.remove(pointer)


def scene(s, ctx):
    seed = ctx["seed"]
    space = a.optional(s, ctx["game_globals"], "space", seed)
    sid = w.scalar(s, a.optional(s, space, "dungeon_sid", seed))
    if type(sid) is not int or not is_supported_pve_sid(sid):
        raise c.ProbeFailure("sync_snapshot_outside_verified_pve")
    scene_id = w.scalar(s, a.optional(s, space, "_space_id", seed))
    if not isinstance(scene_id, str) or not scene_id:
        raise c.ProbeFailure("sync_snapshot_scene_identity")
    return space, sid, scene_id


def sample(s, ctx, *, expected_scene=None, expected_sid=None, payload=False):
    space, sid, scene_id = scene(s, ctx)
    if ((expected_scene is not None and expected_scene != scene_id)
            or (expected_sid is not None and expected_sid != sid)):
        raise c.ProbeFailure("sync_snapshot_scene_changed")
    seed = ctx["seed"]
    result = {"timestamp": w.now(), "dungeon_sid": sid, "scene_id": scene_id,
              "own_entity_id": ctx["entity_id"], "actors": [], "target_lock_required": False,
              "skill_damage_semantics_verified": False, "lossless_capture_verified": False,
              "is_complete_combat_log": False}
    actors = [(ctx["entity_id"], ctx["player"], "own_player")]
    registry = a.optional(s, space, "_entities", seed)
    for entity, obj in candidates.registry_entries(s, registry):
        if entity == ctx["entity_id"]: continue
        if "Npc" not in classes.class_names(s, obj): continue
        if len(actors) >= MAX_ACTORS: raise c.ProbeFailure("sync_snapshot_actor_bound")
        actors.append((entity, obj, "current_scene_npc_not_yet_boss_verified"))
    for entity, obj, role in actors:
        if w.scalar(s, a.optional(s, obj, "id", seed)) != entity:
            raise c.ProbeFailure("sync_snapshot_actor_identity")
        queue = a.optional(s, obj, "_sync_event_stack", seed)
        row = {"entity_id": entity, "role": role, "queue_header": diagnostic.shape(s, queue)}
        if payload:
            row["queue_snapshot"] = snapshot(s, queue)
        if a.optional(s, obj, "_sync_event_stack", seed) != queue:
            raise c.ProbeFailure("sync_snapshot_queue_binding_changed")
        result["actors"].append(row)
    after, after_sid, after_scene = scene(s, ctx)
    if after != space or after_sid != sid or after_scene != scene_id or a.optional(s, space, "_entities", seed) != registry:
        raise c.ProbeFailure("sync_snapshot_scope_changed")
    if w.scalar(s, a.optional(s, ctx["server_player"], "id", seed)) != ctx["entity_id"]:
        raise c.ProbeFailure("sync_snapshot_own_avatar_changed")
    return result
