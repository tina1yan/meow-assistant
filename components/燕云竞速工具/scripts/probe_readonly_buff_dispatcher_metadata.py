"""Single bounded Buff dispatcher metadata probe. No Buff payloads or Hook.
Reads loaded class/method metadata for one verified local player only.
Never enables privileges, calls game methods, scans heaps or retries failure.
"""
from pathlib import Path
import argparse, hashlib, json
import probe_readonly_native_transport_binding as b
from verify_buff_receive_contract import verify
n, own, a, c, w, t = b.n, b.own, b.a, b.c, b.w, b.t
SUCCESS = "buff_dispatcher_metadata_only_not_capture"
CLASS_PATHS = {
    "selected_dispatcher": ("package", "loaded", "hexm.common.dispatcher", "Dispatcher"),
    "native_dispatcher": ("HexPlugin", "NewDispatcher"),
    "native_alias": ("HexPlugin", "Dispatcher"),
}

def inspect_method(s, klass, seed, base, pe, decoder):
    previous = t.METHOD
    t.METHOD = "dispatch"
    try:
        chain = t.class_method_chain(s, klass, seed, base, pe.image_size)
    finally:
        t.METHOD = previous
    method = chain.pop("method", None)
    result = {"class_chain": chain}
    if method is None:
        result["status"] = "method_not_resolved_no_fallback"
        return result
    identity = n.native_identity(s, method, base, pe.image_size)
    result["identity"] = identity
    if identity.get("rva") == hex(b.WRAPPER_RVA) and method.get("tag") == 0x66:
        result["binding"] = b.read_binding(s, method, base, pe, decoder)
    elif method.get("tag") == 0x16 and identity.get("status") == "native_entry_identity_only":
        # A freshly named light-C entry has no CClosure descriptor. Read only
        # its executable-code prefix, twice, inside the selected image.
        result["code_sample"] = b.read_code(s, base, pe, int(identity["rva"],16),
                                            "named_dispatch_light_c", decoder)
        result["status"] = "named_code_only_abi_unverified"
    else:
        result["status"] = "unverified_binding_no_fallback"
    return result

def inspect_context(s, ctx, pe, decoder):
    base = s.api.main_module(s.handle, str(pe.path))
    result = {"status": SUCCESS, "own_entity_id": ctx["entity_id"],
              "classes": {}, "recipient_dispatchers": {},
              "buff_payload_read": False, "hook_started": False,
              "callback_abi_verified": False, "next_combat_test_ready": False}
    s.report["buff_dispatcher_partial"] = result
    values = {}
    for name, path in CLASS_PATHS.items():
        value, trail = t.raw_path(s, ctx["globals"], path, ctx["seed"])
        values[name] = value
        row = {"path": list(path), "trail": trail}
        result["classes"][name] = row
        if value.get("tag") == 0x4b:
            row.update(inspect_method(s, value, ctx["seed"], base, pe, decoder))
        else:
            row["status"] = "unsupported_or_missing_class_no_fallback"
    result["native_alias_matches"] = values["native_dispatcher"] == values["native_alias"]
    for name in ("player", "server_player"):
        actor = ctx[name]
        value = a.optional(s, actor, "data_dispatcher", ctx["seed"])
        row = {"value_type": value.get("type"), "value_tag": value.get("tag")}
        result["recipient_dispatchers"][name] = row
        if value.get("tag") == 0x4c:
            address = int(value["pointer"], 16)
            raw = s.read(address, 48)
            if raw[8] != 12 or raw[24] != 0x4b or raw[40] != 0x5a:
                raise c.ProbeFailure("buff_dispatcher_instance_layout")
            klass = {"tag": 0x4b, "type": "custom_class", "pointer": hex(int.from_bytes(raw[16:24], "little"))}
            row["class_matches_selected"] = klass["pointer"] == values["selected_dispatcher"].get("pointer")
            row.update(inspect_method(s, klass, ctx["seed"], base, pe, decoder))
            if s.read(address, 48) != raw:
                raise c.ProbeFailure("buff_dispatcher_instance_changed")
        else:
            row["status"] = "unsupported_instance_no_payload_followed"
        if a.optional(s, actor, "data_dispatcher", ctx["seed"]) != value:
            raise c.ProbeFailure("buff_dispatcher_reference_changed")
    for name, path in CLASS_PATHS.items():
        value, _ = t.raw_path(s, ctx["globals"], path, ctx["seed"])
        if value != values[name]:
            raise c.ProbeFailure("buff_dispatcher_class_selection_changed")
    return result

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--game-root", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        raise FileExistsError("Never overwrite evidence")
    config = json.loads((args.out.parent / "launch_config.json").read_text("utf-8-sig"))
    if config.get("inspect_buff_dispatcher_metadata") is not True or config.get("game_pid") != args.pid or config.get("game_root") != args.game_root:
        raise ValueError("Explicit finite dispatcher metadata scope required")
    if not verify()["passed"]:
        raise ValueError("Buff static receive contracts failed")
    pe = c.common.PE(Path(args.game_root) / "Engine/Binaries/Win64r/yysls.exe")
    plan = own.identity.load_plan()
    if hashlib.sha256(pe.data).hexdigest() != plan["selected_image_sha256"]:
        raise ValueError("Game image changed; no memory access")
    decoder = c.common.make_decoder()
    original = own.Session
    own.Session = n.GuardedSession
    try:
        report = n.execute_once(args.pid, args.game_root, probe_fn=lambda pid, root:
            own.collect(pid, root, pe, config, plan, api=n.CodeAPI(),
                        inspector=lambda s, ctx: inspect_context(s, ctx, pe, decoder)))
    finally:
        own.Session = original
    if report["status"] == own.SUCCESS and (report.get("game_probe") or {}).get("context", {}).get("status") == SUCCESS:
        report["status"] = SUCCESS
        report["game_probe"]["status"] = SUCCESS
    report["scope"] = "Named dispatcher class/method metadata and code only; no Buff values, native instance payloads, game calls, Hook or retries."
    report["hook_started"] = False
    report["next_combat_test_ready"] = False
    with args.out.open("x", encoding="utf8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({"status": report["status"], "next_combat_test_ready": False}))
    return 0 if report["status"] == SUCCESS else 2

if __name__ == "__main__":
    raise SystemExit(main())
