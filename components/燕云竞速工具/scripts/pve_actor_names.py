"""Current-scene avatar names; exact keys only, no getters or game calls."""
import hashlib
import json
from pathlib import Path
import time

import inspect_readonly_pve_attribution as a
import pve_npc_property_schema as native
import pve_unlocked_candidates as candidates
from watch_readonly_pve_target_buffs import class_names, scalar_field
from yylogs.actor_names import valid_name


AVATARS = frozenset(("PlayerAvatar", "Avatar", "AIAvatar"))


class NameReadSession(a.c.PveSession):
    def __init__(self, api, handle, report):
        super().__init__(api, handle, report, max_calls=6000, max_bytes=256 * 1024)
        self.deadline = time.monotonic() + 0.15

    def read(self, address, size):
        if time.monotonic() >= self.deadline:
            raise a.c.ProbeFailure("actor_name_sample_deadline")
        return super().read(address, size)


def _map_fields(s, obj, keys, seed, image_base, pe):
    metadata = native.read_map_native_metadata(s, obj, seed, image_base, pe.image_size)
    lookup = native.read_area_map_lookup_code(s, {"map_native_metadata": metadata}, image_base, pe)
    backing = native.read_map_native_backing(s, obj, metadata, lookup, image_base, pe.image_size)
    if not any(row["label"] == "override_property_value"
               and row["sha256"] == "170b1082e41594244df59e1599b5768d3280947ba554f2f8dc83959067e0375c"
               for row in backing["slots"]):
        return {}
    address = int(obj["pointer"], 16)
    head = s.read(address, 64)
    payload = s.read(address + 64, 16)
    pointer = int.from_bytes(payload[8:16], "little")
    state_bytes = s.read(pointer + 0x20, 8)
    state = int.from_bytes(state_bytes, "little")
    members = s.read(state + 0x10, 16)
    override = int.from_bytes(members[8:16], "little")
    schema_bytes = s.read(override + 0x10, 8)
    schema = int.from_bytes(schema_bytes, "little")
    if not schema:
        return {}
    header = s.read(schema, 56)

    def read():
        rows = native.read_native_named_properties(
            s, override, schema, header, seed, image_base, pe.image_size, keys)
        for row in rows:
            if (row.get("key") == "nickname" and row.get("exact_key_verified") is True
                    and row.get("handler_rva") == "0x2ff2ba0"):
                index = row["index"]
                data_bytes = s.read(override + 0x18, 8)
                data = int.from_bytes(data_bytes, "little")
                slot = s.read(data + index * 16, 16)
                if slot[8] != row["native_kind"]:
                    raise a.c.ProbeFailure("actor_name_string_type_changed")
                row["raw_value"] = native.read_bounded_native_string(
                    s, int.from_bytes(slot[:8], "little"))
                if s.read(data + index * 16, 16) != slot or s.read(override + 0x18, 8) != data_bytes:
                    raise a.c.ProbeFailure("actor_name_string_changed")
        return rows

    rows = read()
    if rows != read():
        raise a.c.ProbeFailure("actor_name_property_changed")
    for address_, before in ((address, head), (address + 64, payload),
                             (pointer + 0x20, state_bytes), (state + 0x10, members),
                             (override + 0x10, schema_bytes), (schema, header)):
        if s.read(address_, len(before)) != before:
            raise a.c.ProbeFailure("actor_name_map_changed")
    return {row["key"]: row for row in rows if row.get("exact_key_verified") is True}


def _property_root(s, obj, seed, image_base, pe):
    """Same code-pinned area.prop backing used by the existing HP reader."""
    area = a.optional(s, obj, "area", seed)
    if area.get("tag") != 0x4c:
        return None
    metadata = native.read_area_metadata(s, obj, seed, image_base, pe.image_size)
    method = next((row["named_fields"].get("prop", {}) for row in metadata.get("chain", [])
                   if row["class_name"] == "area"), {})
    if method.get("native_function_rva") != "0x1d9fa20":
        raise a.c.ProbeFailure("actor_name_area_binding_changed")
    for rva, size, digest in (
        (0x1d9fa20, 512, "53337c67e7eb4581d784f6cd21086ad32a609f0c6d66e833de40272052c04c7e"),
        (0x20c45a0, 512, "762bd6e2039a2cbdba9a99bbe8525c7f08da204bceaff69fab8f091db8683134"),
        (0x4e77500, 256, "8cee508a53f2f752c0b1ac4b1a0e86a313d249e93195fb88aa67381226bc6470"),
    ):
        if hashlib.sha256(s.read(image_base + rva, size)).hexdigest() != digest:
            raise a.c.ProbeFailure("actor_name_area_code_changed")
    address = int(area["pointer"], 16)
    header = s.read(address, 64)
    payload = s.read(address + 64, 16)
    if (header[8] != 12 or header[24] != 0x4b
            or not 16 <= int.from_bytes(header[48:56], "little") <= 4096
            or payload[:2] != s.read(image_base + 0x58fd7b0, 2)):
        raise a.c.ProbeFailure("actor_name_area_layout")
    pointer = int.from_bytes(payload[8:16], "little")
    klass = int.from_bytes(header[16:24], "little")
    klass_header = s.read(klass, 72)
    if klass_header[8] != 11 or klass_header[64] != 0x5a:
        raise a.c.ProbeFailure("actor_name_area_class")
    prop_method = s.map_lookup(int.from_bytes(klass_header[56:64], "little"), "prop", seed)
    if prop_method.get("tag") != 0x66:
        raise a.c.ProbeFailure("actor_name_area_closure")
    closure_address = int(prop_method["pointer"], 16)
    closure = s.read(closure_address, 56)
    if (closure[8] != 0x26 or not 1 <= closure[16] <= 8
            or int.from_bytes(closure[32:40], "little") != image_base + 0x1d9fa20):
        raise a.c.ProbeFailure("actor_name_area_closure_layout")
    upvalue = a.c.lua.value(closure[40:56])
    if upvalue.get("tag") != 2:
        raise a.c.ProbeFailure("actor_name_area_upvalue")
    descriptor = int(upvalue["pointer"], 16)
    if not image_base <= descriptor <= image_base + pe.image_size - 16:
        raise a.c.ProbeFailure("actor_name_area_descriptor")
    descriptor_bytes = s.read(descriptor, 16)
    if int.from_bytes(descriptor_bytes[8:16], "little") != image_base + 0x20c45a0:
        raise a.c.ProbeFailure("actor_name_area_callback")
    impl_bytes = s.read(pointer + 16, 8)
    impl = int.from_bytes(impl_bytes, "little")
    prop_bytes = s.read(impl + 0x230, 8)
    prop = int.from_bytes(prop_bytes, "little")
    if not prop:
        return None
    if s.read(prop, 16)[8] != 12:
        raise a.c.ProbeFailure("actor_name_property_layout")
    for address_, before in ((address, header), (address + 64, payload),
                             (pointer + 16, impl_bytes), (impl + 0x230, prop_bytes),
                             (klass, klass_header), (closure_address, closure),
                             (descriptor, descriptor_bytes)):
        if s.read(address_, len(before)) != before:
            raise a.c.ProbeFailure("actor_name_area_changed")
    if a.optional(s, obj, "area", seed) != area:
        raise a.c.ProbeFailure("actor_name_area_owner_changed")
    return {"type": "unknown", "tag": 0x4c, "pointer": hex(prop)}


def read_server_name(s, server, seed, image_base, pe):
    base = a.optional(s, server, "base", seed)
    root = None
    if not a.exists(base):
        root = _property_root(s, server, seed, image_base, pe)
        if root is None:
            return None, "unavailable"
        base = _map_fields(s, root, ("base",), seed, image_base, pe).get(
            "base", {}).get("_scoped_gc_object", {"type": "missing"})
    if not a.exists(base):
        return None, "unavailable"
    nickname = a.optional(s, base, "nickname", seed)
    value = native.w.scalar(s, nickname) if a.exists(nickname) else None
    own_value = value
    source = "server.base.nickname"
    if not valid_name(value) and base.get("tag") == 0x4c:
        value = _map_fields(s, base, ("nickname",), seed, image_base, pe).get(
            "nickname", {}).get("raw_value")
        source = "server.area.prop.base.nickname"
    if root is not None and _property_root(s, server, seed, image_base, pe) != root:
        raise a.c.ProbeFailure("actor_name_property_root_changed")
    if root is not None:
        again = _map_fields(s, root, ("base",), seed, image_base, pe).get(
            "base", {}).get("_scoped_gc_object")
        if again != base:
            raise a.c.ProbeFailure("actor_name_base_changed")
    elif a.optional(s, server, "base", seed) != base:
        raise a.c.ProbeFailure("actor_name_base_changed")
    if valid_name(own_value):
        again = a.optional(s, base, "nickname", seed)
        if not a.exists(again) or native.w.scalar(s, again) != own_value:
            raise a.c.ProbeFailure("actor_name_nickname_changed")
    return (value.strip(), source) if valid_name(value) else (None, "unavailable")


def sample_actor_names(s, ctx, scope, image_base, pe, *, cursor=0, batch_size=4):
    """Rotate over current actors, including actors arriving after preflight."""
    seed = ctx["seed"]
    space = a.optional(s, ctx["game_globals"], "space", seed)

    def check_scene():
        if (ctx.get("entity_id") != scope["own_entity_id"]
                or scalar_field(s, space, "_space_id", seed) != scope["scene_id"]
                or scalar_field(s, space, "dungeon_sid", seed) != scope["dungeon_sid"]
                or a.optional(s, ctx["game_globals"], "space", seed) != space):
            raise a.c.ProbeFailure("actor_name_scene_changed")

    check_scene()
    entities = a.optional(s, space, "_entities", seed)
    roster = sorted(candidates.registry_entries(s, entities), key=lambda item: item[0])
    package = s.lookup(ctx["globals"], "package", seed)
    loaded = a.optional(s, package, "loaded", seed)
    manager = a.optional(s, a.optional(s, loaded, "common.EntityManager", seed), "EntityManager", seed)
    registry = a.optional(s, manager, "_entities", seed)
    rows = []
    count = min(batch_size, len(roster))
    for offset in range(count):
        entity, local = roster[(cursor + offset) % len(roster)]
        classes = class_names(s, local)
        if not AVATARS.intersection(classes) and "Npc" not in classes:
            continue
        if scalar_field(s, local, "id", seed) != entity:
            raise a.c.ProbeFailure("actor_name_local_identity_changed")
        server_id = scalar_field(s, local, "entity_id", seed)
        server = a.optional(s, registry, server_id, seed) if isinstance(server_id, str) else {"type": "missing"}
        name, source, name_error = None, "unavailable", None
        if AVATARS.intersection(classes) and "Npc" not in classes and a.exists(server):
            server_classes = class_names(s, server)
            if (scalar_field(s, server, "id", seed) != server_id
                    or not AVATARS.intersection(server_classes) or "Npc" in server_classes):
                raise a.c.ProbeFailure("actor_name_server_identity_changed")
            try:
                name, source = read_server_name(s, server, seed, image_base, pe)
            except a.c.ProbeFailure as exc:
                # Keep other actors moving; the same entity can resolve next pass.
                name, source = None, "unavailable"
                name_error = exc.operation
        if not name:
            from capture_pve_damage_entry import read_character_name
            name, source = read_character_name(s, local, seed, classes)
        if ((isinstance(server_id, str) and a.optional(s, registry, server_id, seed) != server)
                or a.optional(s, entities, entity, seed) != local
                or scalar_field(s, local, "id", seed) != entity
                or scalar_field(s, local, "entity_id", seed) != server_id
                or (a.exists(server) and scalar_field(s, server, "id", seed) != server_id)):
            raise a.c.ProbeFailure("actor_name_entity_changed")
        rows.append({"entity_id": entity, "class_names": classes, "character_name": name,
                     "character_name_source": source, "is_own": entity == scope["own_entity_id"],
                     "party_membership_verified": False})
        if name_error:
            rows[-1]["name_read_error"] = name_error
    check_scene()
    if a.optional(s, space, "_entities", seed) != entities or a.optional(s, manager, "_entities", seed) != registry:
        raise a.c.ProbeFailure("actor_name_registry_changed")
    return rows, (cursor + count) % max(1, len(roster))


class ActorNameJournal:
    """Optional read channel on the existing observer handle; never starts it."""
    def __init__(self, folder, scope, config):
        self.scope = {key: scope[key] for key in ("scene_id", "dungeon_sid", "own_entity_id")}
        self.scope.update(session_id=Path(folder).name, game_pid=config["game_pid"],
                          process_creation_ticks=int(config["game_creation_native_utc_ticks"]))
        self.stream = (Path(folder) / "actor_names.jsonl").open("x", encoding="utf-8")
        self.next_poll = 0
        self.cursor = self.sequence = self.failures = 0
        self.last = {}

    def observe(self, api, handle, ctx, image_base, pe):
        if time.monotonic() < self.next_poll or self.sequence >= 4096:
            return
        self.next_poll = time.monotonic() + .5
        report = {"read_calls_attempted": 0, "requested_bytes": 0, "bytes_transferred": 0}
        session = NameReadSession(api, handle, report)
        try:
            rows, self.cursor = sample_actor_names(
                session, ctx, self.scope, image_base, pe, cursor=self.cursor)
            changed = [row for row in rows if self.last.get(row["entity_id"]) != row]
            if not changed:
                return
            self.sequence += 1
            self.stream.write(json.dumps({"schema": "yylogs.actor-names/1", **self.scope,
                "sequence": self.sequence, "observed_at": native.w.now(),
                "game_function_called": False, "scene_actor_metadata": changed},
                ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
            self.stream.flush()
            self.last.update((row["entity_id"], row) for row in changed)
        except (a.c.ProbeFailure, ValueError, OSError, UnicodeError) as exc:
            # Missing names must not interrupt damage, HP or Buff collection.
            self.failures += 1
            self.cursor += 1
            if self.failures == 1:
                from yylogs.manual_recording import atomic_json
                try:
                    atomic_json(Path(self.stream.name).with_name("actor_names_status.json"),
                                {"status": "name_read_unavailable", "reason": getattr(exc, "operation", None) or str(exc)})
                except OSError:
                    pass

    def close(self):
        if not self.stream.closed:
            self.stream.close()
