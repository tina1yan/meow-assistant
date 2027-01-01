"""Exact two-key DynamicAttr fallback reader. No native calls or map enumeration."""
import hashlib
import math
import struct
import inspect_readonly_pve_attribution as a

CODE_PINS = (
    (0x2feb570, 1024, "3216c4dd598fecc0720bfb587840fe0c4df5f7481facec66fb1c5833c932b085"),
    (0x20b0830, 768, "154fba8bac76b5c82588c32aea097c9eaef3639d7d39af0aaef3a87866b5a390"),
    (0x20b3300, 512, "70307a48b4c9e7b88d6205f7fb97426e5d38f62187fa735938ea660def63f693"),
)


def read_fields(s, fallback, header, seed, image_base):
    code = None
    for rva, size, digest in CODE_PINS:
        raw = s.read(image_base+rva, size)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise a.c.ProbeFailure("qi_fallback_code_changed")
        if rva == 0x2feb570:
            code = raw
    # The jump table is inside the pinned getter, not a guessed enum order.
    targets = struct.unpack_from("<6I", code, 0x2feb704-0x2feb570)
    if targets.count(0x2feb620) != 1 or targets.count(0x2feb64d) != 1:
        raise a.c.ProbeFailure("qi_fallback_numeric_branches_changed")
    if hasattr(s, "report"):
        s.report["qi_fallback_type_targets"] = [hex(target) for target in targets]
    vtbytes = s.read(fallback, 8)
    vtable = int.from_bytes(vtbytes, "little")
    slot = s.read(vtable+0xe8, 8)
    if int.from_bytes(slot, "little") != image_base+0x2feb570:
        raise a.c.ProbeFailure("qi_fallback_virtual_binding_changed")
    sentinel = int.from_bytes(header[8:16], "little")
    buckets = int.from_bytes(header[24:32], "little")
    end = int.from_bytes(header[32:40], "little")
    mask = int.from_bytes(header[48:56], "little")
    if not 1 <= mask <= 4095 or mask & (mask+1) or end-buckets != 16*(mask+1):
        raise a.c.ProbeFailure("qi_fallback_hash_layout")
    guards = [(fallback, vtbytes), (vtable+0xe8, slot), (fallback+16, header)]
    rows = []
    for key in ("2", "2_MAX"):
        wanted = key.encode("ascii")
        hv = a.c.lua.lua_hash(key, seed)
        bucket_address = buckets+16*(hv & mask)
        bucket = s.read(bucket_address, 16)
        guards.append((bucket_address, bucket))
        last = int.from_bytes(bucket[:8], "little")
        node = int.from_bytes(bucket[8:16], "little")
        seen = set()
        row = {"key": key, "status": "absent", "exact_key_verified": False,
               "storage": "native_fallback_inline"}
        if node != sentinel:
            for _ in range(8):
                if node in seen:
                    raise a.c.ProbeFailure("qi_fallback_collision_cycle")
                seen.add(node)
                nb = s.read(node, 40)
                kptr = int.from_bytes(nb[16:24], "little") & ~7
                kh = s.read(kptr, 56)
                guards.extend(((node, nb), (kptr, kh)))
                if int.from_bytes(kh[8:16], "little") == hv and kh[20] == 1:
                    # Verify the same equality implementation for the actual key.
                    equality_slot = int.from_bytes(kh[:8], "little")+0x28
                    equality = s.read(equality_slot, 8)
                    guards.append((equality_slot, equality))
                    if int.from_bytes(equality, "little") != image_base+0x20b3300:
                        raise a.c.ProbeFailure("qi_fallback_key_binding_changed")
                    length = int.from_bytes(kh[40:48], "little")
                    capacity = int.from_bytes(kh[48:56], "little")
                    if not length <= capacity <= 4096:
                        raise a.c.ProbeFailure("qi_fallback_key_string_layout")
                    if length == len(wanted):
                        if capacity >= 16:
                            text_address = int.from_bytes(kh[24:32], "little")
                            text = s.read(text_address, length)
                            guards.append((text_address, text))
                        else:
                            text = kh[24:24+length]
                        if text == wanted:
                            kind = nb[32]
                            handler = targets[kind] if kind < len(targets) else None
                            row.update(exact_key_verified=True, native_kind=kind,
                                       handler_rva=hex(handler) if handler is not None else None,
                                       status="unsupported_native_type_no_interpretation")
                            if handler == 0x2feb620:
                                row.update(raw_value=int.from_bytes(nb[24:32], "little", signed=True),
                                           status="raw_native_value")
                            elif handler == 0x2feb64d:
                                value = struct.unpack("<d", nb[24:32])[0]
                                if not math.isfinite(value):
                                    raise a.c.ProbeFailure("qi_fallback_nonfinite")
                                row.update(raw_value=value, status="raw_native_value")
                            break
                if node == last:
                    break
                node = int.from_bytes(nb[8:16], "little")
            else:
                raise a.c.ProbeFailure("qi_fallback_collision_bound")
        rows.append(row)
    for address, snapshot in guards:
        if s.read(address, len(snapshot)) != snapshot:
            raise a.c.ProbeFailure("qi_fallback_group_changed")
    return rows
