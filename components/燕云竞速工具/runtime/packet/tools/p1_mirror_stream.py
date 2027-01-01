"""Maoniang mirror arena state stream (read-only from decoded packets).

Extracts the five copper mirrors (No 22800018), flying mirrors / portals
(22800019 & 22800029), shopkeepers (22800016), delivery cats (22800017) and
delivery targets (22800030) from AreaCreateEntityMsg / AoiProp updates.

Only public scene props already delivered to this client are read. The stream
does not touch combat timing, snapshots or existing ledgers; the pipeline
writes its small state snapshot to a session-level JSON file.
"""
from __future__ import annotations

import hashlib

import collections


MIRROR_NO = 22800018
PORTAL_NOS = {22800019, 22800029}
SHOP_NO = 22800016
CAT_NO = 22800017
TARGET_NO = 22800030
STATE_KEYS = ("maoniang_mirror_state", "maoniang_portal_state")
MIRROR_FIELDS = (
    "interactable", "blocked_by_buff", "state_version", "rotating",
    "rotation_id", "rotation_finished", "cancelled_rotation_id",
    "target_yaw", "usable", "yaw",
)
PORTAL_FIELDS = ("yaw", "usable", "state_version")


def _has(v, name):
    try:
        return v.HasField(name)
    except Exception:
        return False


class MirrorStream:
    def __init__(self, preset=None):
        if preset is None:
            from property_preset import get_preset
            preset = get_preset()
        self.preset = preset
        self.names = preset.names
        self.guids = {}          # guid -> actorHash
        self.numbers = {}        # actorHash -> template No
        self.entities = collections.defaultdict(dict)  # kind -> actor -> row
        self.revision = 0
        self.updated_at = None
        self._last_sig = None
        self._dirty = False

    # ── PropValue / PropDict helpers ──
    def pv(self, value):
        if value is None:
            return None
        try:
            if _has(value, "sindex"):
                return self.names.get(int(value.sindex), "sindex:" + str(int(value.sindex)))
            if _has(value, "svalue"):
                raw = value.svalue
                try:
                    return raw.decode("utf-8")
                except UnicodeDecodeError:
                    return None
            for field in ("ivalue", "fvalue", "dvalue", "bvalue", "flag", "itype"):
                if _has(value, field):
                    return getattr(value, field)
        except Exception:
            return None
        return None

    @staticmethod
    def item_name(item):
        try:
            return item.name if hasattr(item, "name") else None
        except Exception:
            return None

    def item_name_text(self, item):
        if not _has(item, "name"):
            try:
                return str(item.name) if item.name else None
            except Exception:
                return None
        return self.pv(item.name)

    @staticmethod
    def _find_item(items, key):
        for item in items:
            try:
                name = item.name
            except Exception:
                continue
            # names without sindex are plain strings in the decoded object
            text = name if isinstance(name, str) else None
            if text == key:
                return item
        return None

    def _named_item(self, items, key):
        for item in items:
            if not _has(item, "name"):
                continue
            if self.pv(item.name) == key:
                return item
        return None

    def _dict_items(self, item):
        if item is None or not _has(item, "dict"):
            return ()
        try:
            return item.dict.item
        except Exception:
            return ()

    def _dict_value(self, pd, fields=None):
        out = {}
        for item in pd.item:
            if not _has(item, "name"):
                continue
            name = self.pv(item.name)
            if not isinstance(name, str):
                continue
            if fields is not None and name not in fields:
                continue
            if _has(item, "dict"):
                out[name] = self._dict_value(item.dict)
            elif _has(item, "value"):
                out[name] = self.pv(item.value)
        return out

    def _scan_state_dicts(self, items, out, depth=0):
        """Find maoniang_*_state anywhere under a prop tree (small subtrees only)."""
        if depth > 8:
            return
        for item in items:
            if _has(item, "name"):
                name = self.pv(item.name)
                if name in STATE_KEYS and _has(item, "dict"):
                    fields = MIRROR_FIELDS if name == "maoniang_mirror_state" else PORTAL_FIELDS
                    out.setdefault(name, {}).update(self._dict_value(item.dict, fields))
                    continue
            if _has(item, "dict"):
                self._scan_state_dicts(item.dict.item, out, depth + 1)

    def _pos_xz(self, position_info):
        try:
            if position_info is not None and _has(position_info, "pos"):
                p = position_info.pos
                return [round(float(p.x), 3), round(float(p.z), 3)]
        except Exception:
            pass
        return None

    # ── IDs / lifecycle ──
    def _track_ids(self, msg):
        fields = msg.DESCRIPTOR.fields_by_name
        if msg.DESCRIPTOR.name == "SpaceData" and _has(msg, "dict"):
            changed = bool(self.entities or self.guids)
            self.guids.clear()
            self.numbers.clear()
            self.entities.clear()
            if changed:
                self._dirty = True
                self._last_sig = None
            return True
        if "guid" in fields and "id" in fields and fields["id"].type == fields["id"].TYPE_BYTES and msg.id:
            actor = hashlib.sha256(msg.id).hexdigest()[:16]
            if actor not in self.numbers and msg.DESCRIPTOR.name == "AreaCreateEntityMsg":
                pass
            self.guids[int(msg.guid)] = actor
        if msg.DESCRIPTOR.name == "AoiGuid":
            for field in ("leave", "remove"):
                for raw_guid in getattr(msg, field):
                    guid = int(raw_guid)
                    actor = self.guids.pop(guid, None)
                    if actor is None:
                        continue
                    for kind in list(self.entities):
                        if actor in self.entities[kind]:
                            self.entities[kind].pop(actor, None)
                            self._dirty = True
        return False

    # ── Message entry ──
    def consume(self, msg, observed_at=None):
        reset = self._track_ids(msg)
        if msg.DESCRIPTOR.name == "AreaCreateEntityMsg":
            self._on_create(msg, observed_at)
        elif msg.DESCRIPTOR.name == "AoiProp":
            self._on_aoi_prop(msg, observed_at)
        elif msg.DESCRIPTOR.name == "AoiInfo":
            self._on_aoi_info(msg, observed_at)
        if observed_at:
            self.updated_at = observed_at
        if reset and not self.entities:
            self._dirty = True
        if not self._dirty:
            return None
        snapshot = self.snapshot()
        sig = self._signature(snapshot)
        if sig == self._last_sig:
            self._dirty = False
            return None
        self.revision += 1
        snapshot["revision"] = self.revision
        self._last_sig = sig
        self._dirty = False
        return snapshot

    @staticmethod
    def _root_items(container):
        """Create messages wrap all root props in one unnamed PropDict item."""
        items = list(container)
        if len(items) == 1 and not items[0].HasField("name") and items[0].HasField("dict"):
            return list(items[0].dict.item)
        return items

    def _on_create(self, msg, observed_at):
        actor = self.guids.get(int(msg.guid))
        if actor is None and msg.id:
            actor = hashlib.sha256(msg.id).hexdigest()[:16]
            self.guids[int(msg.guid)] = actor
        if not actor:
            return
        props = self._root_items(msg.props.props) if _has(msg, "props") else ()
        top_no = self._named_item(props, "No")
        no = None
        if top_no is not None and _has(top_no, "value"):
            try:
                no = int(self.pv(top_no.value))
            except (TypeError, ValueError):
                no = None
        if no is None:
            return
        self.numbers[actor] = no
        if no not in (MIRROR_NO, *PORTAL_NOS, SHOP_NO, CAT_NO, TARGET_NO):
            return
        pos = self._pos_xz(msg.props.pos) if _has(msg, "props") and _has(msg.props, "pos") else None
        if pos is None:
            return
        serial = None
        serial_item = self._named_item(props, "serial_id")
        if serial_item is not None and _has(serial_item, "value"):
            try:
                serial = int(self.pv(serial_item.value))
            except (TypeError, ValueError):
                serial = None
        yaw = None
        init_yaw_item = self._named_item(props, "init_yaw")
        if init_yaw_item is not None and _has(init_yaw_item, "value"):
            try:
                yaw = float(self.pv(init_yaw_item.value))
            except (TypeError, ValueError):
                yaw = None
        states = {}
        self._scan_wanfa_states(props, states)
        base = {
            "actor": actor, "guid": str(int(msg.guid)), "no": no,
            "serial_id": serial, "pos": pos, "yaw": yaw,
            "observedAt": observed_at, "createdAt": observed_at,
        }
        if no == MIRROR_NO:
            row = {**base, "kind": "mirror"}
            row.update(states.get("maoniang_mirror_state") or {})
            if row.get("yaw") is None and yaw is not None:
                row["yaw"] = yaw
            self.entities["mirrors"][actor] = row
            self._dirty = True
        elif no in PORTAL_NOS:
            row = {**base, "kind": "portal"}
            row.update(states.get("maoniang_portal_state") or {})
            if row.get("yaw") is None and yaw is not None:
                row["yaw"] = yaw
            self.entities["portals"][actor] = row
            self._dirty = True
        elif no == SHOP_NO:
            self.entities["shops"][actor] = {**base, "kind": "shop"}
            self._dirty = True
        elif no == CAT_NO:
            row = {**base, "kind": "cat", "spawn_pos": list(pos)}
            cat_state = {}
            self._scan_cat_state(props, cat_state)
            row.update(cat_state)
            self.entities["cats"][actor] = row
            self._dirty = True
        elif no == TARGET_NO:
            self.entities["targets"][actor] = {**base, "kind": "target"}
            self._dirty = True

    def _scan_wanfa_states(self, props, out):
        wanfa = self._named_item(props, "wanfa_data")
        sync = self._named_item(self._dict_items(wanfa), "sync_ex")
        for item in self._dict_items(sync):
            if not _has(item, "name"):
                continue
            name = self.pv(item.name)
            if name in STATE_KEYS and _has(item, "dict"):
                fields = MIRROR_FIELDS if name == "maoniang_mirror_state" else PORTAL_FIELDS
                out.setdefault(name, {}).update(self._dict_value(item.dict, fields))

    def _scan_cat_state(self, props, out):
        wanfa = self._named_item(props, "wanfa_data")
        sync = self._named_item(self._dict_items(wanfa), "sync_ex")
        for item in self._dict_items(sync):
            if not _has(item, "name"):
                continue
            name = self.pv(item.name)
            if not isinstance(name, str):
                continue
            if name == "maoniang_cat_state" and _has(item, "dict"):
                out.update(self._dict_value(
                    item.dict,
                    ("status", "yaw", "good_buff", "route_effect", "remaining_bounces"),
                ))
            elif name in ("status", "yaw") and _has(item, "value"):
                out[name] = self.pv(item.value)

    def _on_aoi_info(self, msg, observed_at):
        """Live poses: AoiInfo pushes x/z + yaw for moving entities (~0.2s)."""
        changed = False
        try:
            entries = list(msg.pos)
        except Exception:
            return
        for pi in entries:
            try:
                guid = int(pi.guid)
            except (AttributeError, TypeError, ValueError):
                continue
            actor = self.guids.get(guid)
            if actor is None:
                continue
            row = self.entities.get("cats", {}).get(actor)
            if row is None:
                continue
            row_changed = False
            try:
                if pi.HasField("pos"):
                    p = pi.pos
                    px, pz = float(p.x), float(p.z)
                    if abs(px) > 1e-6 or abs(pz) > 1e-6:
                        new_pos = [round(px, 3), round(pz, 3)]
                        if row.get("pos") != new_pos:
                            row["pos"] = new_pos
                            row_changed = True
                if pi.HasField("dir"):
                    yaw = round(float(pi.dir.yaw), 4)
                    old = row.get("yaw")
                    if old is None or abs(float(old) - yaw) > 0.008:
                        row["yaw"] = yaw
                        row_changed = True
                if pi.HasField("speed"):
                    speed = round(float(pi.speed), 3)
                    if speed > 0 and row.get("speed") != speed:
                        row["speed"] = speed
                        row_changed = True
            except (AttributeError, TypeError, ValueError):
                continue
            if row_changed:
                row["poseAt"] = observed_at
                row["observedAt"] = observed_at
                changed = True
        if changed:
            self._dirty = True

    def _on_aoi_prop(self, msg, observed_at):
        actor = self.guids.get(int(msg.guid))
        if actor is None:
            return
        no = self.numbers.get(actor)
        if no not in (MIRROR_NO, *PORTAL_NOS):
            return
        states = {}
        root = self._root_items(msg.props)
        self._scan_state_dicts(root, states)
        if not states:
            return
        kind = "mirrors" if no == MIRROR_NO else "portals"
        row = self.entities[kind].get(actor)
        if row is None:
            pos = self._pos_xz(msg.pos) if msg.HasField("pos") else None
            if pos is None:
                return
            row = {
                "actor": actor, "guid": str(int(msg.guid)), "no": no,
                "serial_id": None, "pos": pos, "kind": "mirror" if no == MIRROR_NO else "portal",
                "observedAt": observed_at, "createdAt": observed_at,
            }
            self.entities[kind][actor] = row
        changed = False
        for key, values in states.items():
            for k, v in values.items():
                if row.get(k) != v:
                    row[k] = v
                    changed = True
        if changed:
            row["observedAt"] = observed_at
            self._dirty = True

    def snapshot(self):
        def rows(kind):
            out = []
            for row in self.entities.get(kind, {}).values():
                item = dict(row)
                out.append(item)
            out.sort(key=lambda r: (r.get("serial_id") is None, r.get("serial_id") or 0,
                                    r.get("pos") or [0, 0], r.get("actor") or ""))
            return out
        return {
            "schema": "yylogs.maoniang-mirror/1",
            "revision": self.revision,
            "updatedAt": self.updated_at,
            "preset": self.preset.id,
            "mirrors": rows("mirrors"),
            "portals": rows("portals"),
            "shops": rows("shops"),
            "cats": rows("cats"),
            "targets": rows("targets"),
        }

    @staticmethod
    def _signature(snapshot):
        import json
        return json.dumps({
            k: snapshot.get(k) for k in ("mirrors", "portals", "shops", "cats", "targets")
        }, sort_keys=True, ensure_ascii=False, separators=(",", ":"))