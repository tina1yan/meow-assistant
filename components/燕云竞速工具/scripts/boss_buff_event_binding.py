"""Bind one independently selected same-scene Boss to the existing Buff hook.

No hook, scan, target call or capture starts here. Optional channel failures
must remain explicit; the self recipient is never replaced.
"""

def bind_boss_recipient(s, ctx, pe, decoder, result, target_id):
    import pve_buff_lifecycle_context as lifecycle
    from watch_readonly_pve_target_buffs import scalar_field, class_names
    m = lifecycle.m
    scope = result["callback_diagnostic_context"]
    live = result["lifecycle_preflight"]
    if scope.get("pve_verified") is not True or not isinstance(target_id, str) or not target_id.strip() or target_id == scope.get("own_entity_id"):
        raise ValueError("boss_event_scope_unverified")
    recipients = live.get("recipients", [])
    if len(recipients) != 1 or recipients[0].get("kind") != "self" or recipients[0].get("entity_id") != scope.get("own_entity_id"):
        raise ValueError("boss_event_self_binding_invalid")
    seed = ctx["seed"]
    space = m.a.optional(s, ctx["game_globals"], "space", seed)
    def scene_ok():
        return (m.a.optional(s, ctx["game_globals"], "space", seed) == space
                and scalar_field(s, space, "_space_id", seed) == scope["scene_id"]
                and scalar_field(s, space, "dungeon_sid", seed) == scope["dungeon_sid"])
    if not scene_ok():
        raise ValueError("boss_event_scene_mismatch")
    entities = m.a.optional(s, space, "_entities", seed)
    target = m.a.optional(s, entities, target_id, seed)
    if target.get("tag") != 0x4c or scalar_field(s, target, "id", seed) != target_id or "Npc" not in class_names(s, target):
        raise ValueError("boss_event_target_identity_unverified")
    # Buff data events are forwarded by the server-replica entity, not the
    # local rendering NPC. Keep the latter only for the initial _buffs snapshot.
    manager, _ = m.t.raw_path(s, ctx["globals"],
        ("package", "loaded", "common.EntityManager", "EntityManager"), seed)
    if manager.get("tag") != 0x4b:
        raise ValueError("boss_event_server_manager_unavailable")
    registry, _ = m.t.raw_path(s, ctx["globals"],
        ("package", "loaded", "common.EntityManager", "EntityManager", "_entities"), seed)
    if registry.get("tag") not in (0x45, 0x4a):
        raise ValueError("boss_event_server_registry_unavailable")
    server = m.a.optional(s, registry, target_id, seed)
    server_classes = class_names(s, server)
    if (server.get("tag") != 0x4c or scalar_field(s, server, "id", seed) != target_id
            or "Npc" not in server_classes or "BaseServerEntity" not in server_classes):
        raise ValueError("boss_event_server_identity_unverified")
    dispatcher = m.a.optional(s, server, "data_dispatcher", seed)
    if dispatcher.get("tag") != 0x4c or dispatcher.get("pointer") == recipients[0].get("dispatcher"):
        raise ValueError("boss_event_dispatcher_unavailable_or_shared")
    address = int(dispatcher["pointer"], 16)
    header = s.read(address, 48)
    if header[8] != 12 or header[24] != 0x4b or header[40] != 0x5a:
        raise ValueError("boss_event_dispatcher_layout")
    klass = {"tag": 0x4b, "type": "custom_class", "pointer": hex(int.from_bytes(header[16:24], "little"))}
    base = s.api.main_module(s.handle, str(pe.path))
    method = m.inspect_method(s, klass, seed, base, pe, decoder)
    sample = method.get("code_sample") or {}
    verified = result["classes"]["native_dispatcher"]["code_sample"]
    if sample.get("rva") != verified["rva"] or sample.get("sha256") != verified["sha256"]:
        raise ValueError("boss_event_dispatch_entry_unverified")
    if (not scene_ok() or m.a.optional(s, space, "_entities", seed) != entities
            or m.a.optional(s, entities, target_id, seed) != target
            or scalar_field(s, target, "id", seed) != target_id
            or m.t.raw_path(s, ctx["globals"], ("package", "loaded", "common.EntityManager", "EntityManager", "_entities"), seed)[0] != registry
            or m.a.optional(s, registry, target_id, seed) != server
            or scalar_field(s, server, "id", seed) != target_id
            or m.a.optional(s, server, "data_dispatcher", seed) != dispatcher
            or s.read(address, 48) != header):
        raise ValueError("boss_event_binding_changed_during_preflight")
    binding = {"entity_id": target_id, "dispatcher": dispatcher["pointer"], "kind": "boss"}
    # Commit only after all scope/code checks pass; no partial mutation on failure.
    observation = {"enabled": True, "target_entity_id": target_id, "actor": server["pointer"], "local_actor": target["pointer"],
                   "server_manager": manager["pointer"], "server_registry": registry["pointer"], "server_registry_tag": registry["tag"],
                   "dispatcher": dispatcher["pointer"], "scope_verified": True,
                   "classification_basis": "existing_boss_boundary_selected_target",
                   "lifecycle_verified": False, "full_coverage_verified": False}
    live["recipients"] = [dict(recipients[0]), binding]
    live["boss_event_channel"] = observation
    scope["boss_event_observation"] = observation
    return observation
