"""Offline compiler proofs for client sync schema and display routing.

Only handwritten Lua is compiled, never invoked. Original game bytecode is
parsed, never loaded into Lua. Passing means static semantics, NOT lossless
runtime collection, team coverage, encounter binding, or rDPS.
"""
from pathlib import Path
import hashlib
import json
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_pve_combat_stat_schema import BASE, compile_only, opcode_map
from inspect_grey_lua import OPNAMES, walk
from verify_pve_space_data_chain import compare_words


def typed(values):
    return [(type(value).__name__, value) for value in values]


def compare_proto(stock, game, mapping):
    issues = []
    if typed(stock["constants"]) != typed(game["constants"]):
        issues.append({"reason": "typed_constants"})
    for key in ("params", "vararg", "stack", "upvalues"):
        if stock[key] != game[key]:
            issues.append({"reason": "prototype_" + key})
    # Never drop EXTRAARG on an already aligned game stream.
    if len(stock["code"]) == len(game["code"]):
        for pc, (a, b) in enumerate(zip(stock["code"], game["code"])):
            if (a & 127) >= len(OPNAMES) or mapping.get(str(b & 127)) != OPNAMES[a & 127]:
                issues.append({"pc": pc, "reason": "opcode"})
            elif a >> 7 != b >> 7:
                issues.append({"pc": pc, "reason": "operand_bits"})
    else:
        # The sole supported unaligned case is independently checked leaf
        # add_sync_data: stock has its table EXTRAARG; the game omits it.
        extras = [i for i, word in enumerate(stock["code"]) if OPNAMES[word & 127] == "EXTRAARG"]
        if len(stock["code"]) != 11 or len(game["code"]) != 10 or extras != [2] or stock["protos"] or game["protos"]:
            issues.append({"reason": "unsupported_relocation"})
        else:
            issues.extend(compare_words(stock["code"], game["code"], mapping))
    if len(stock["protos"]) != len(game["protos"]):
        issues.append({"reason": "child_count"})
    return issues


def binding(root, path, expected, mapping):
    child = int(path.split(".")[-1])
    names = []
    for i, word in enumerate(root["code"][:-1]):
        if mapping.get(str(word & 127)) != "CLOSURE" or word >> 15 != child:
            continue
        nxt = root["code"][i + 1]
        if mapping.get(str(nxt & 127)) == "SETFIELD" and (nxt >> 24) == ((word >> 7) & 255):
            names.append(root["constants"][(nxt >> 16) & 255])
    return names == [expected]


def verify():
    mapping = opcode_map()
    # Scoped to these compiler-equal functions only. SETFIELD variants reflect
    # game table-creation optimizations and are never a global opcode promise.
    mapping.update({"21": "SETTABLE", "23": "SETFIELD", "30": "NEWTABLE", "71": "EQ", "78": "GTI"})
    cases = [
        ("replicated_sync_schema", "sync_event_schema_hypothesis.lua",
         "static/sync_properties/hexm__common__property_define__common_prop__sync_event_data.json", None, None),
        ("client_harmtext_receiver", "harmtext_receiver_hypothesis.lua",
         "static/harmtext/hexm__client__entities__local__sync__common__sync_harmtext.json", "main.0", "harmtext"),
        ("client_behit_receiver", "behit_receiver_hypothesis.lua",
         "static/sync_queue/hexm__client__entities__local__sync__common__sync_behit.json", "main.0", "behit"),
        ("local_sync_queue_constructor", "sync_queue_constructor_hypothesis.lua",
         "static/sync_queue/hexm__client__entities__local__common_members__sync_base.json", "main.0", "__init_component__"),
    ]
    results = []
    for name, source_name, evidence_name, path, method in cases:
        source = BASE / source_name
        evidence = BASE / evidence_name
        stock = compile_only(source.read_bytes())
        root = json.loads(evidence.read_text(encoding="utf-8"))["chunk"]
        game = root
        if path is not None:
            stock = stock["protos"][0]
            game = next(proto for proto in walk(root) if proto["path"] == path)
        stocks, games = list(walk(stock)), list(walk(game))
        issues = []
        if len(stocks) != len(games):
            issues.append({"reason": "prototype_count"})
        for a, b in zip(stocks, games):
            issues.extend(dict(issue, function=b["path"]) for issue in compare_proto(a, b, mapping))
        bound = path is None or binding(root, path, method, mapping)
        if not bound:
            issues.append({"reason": "method_binding"})
        results.append({"name": name, "passed": not issues, "issues": issues,
                        "game_instruction_count": sum(len(p["code"]) for p in games),
                        "prototype_count": len(games), "method_binding_verified": bound,
                        "source": str(evidence), "source_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
                        "hypothesis_sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    return {
        "kind": "offline_client_sync_source_proof", "passed": all(case["passed"] for case in results),
        "cases": results, "game_process_access": False, "game_bytecode_executed": False,
        "runtime_method_verified": False, "damage_event_captured": False,
        "lossless_capture_verified": False, "skill_capture_ready": False,
        "finding": "A client harmtext handler receives targeted display payloads with visibility gates. SyncEventData stores removable sync items and the local queue starts empty. Neither is proven to retain all combat events.",
        "constraints": ["Never execute game getters or RPCs", "Do not bypass all_show/main_id visibility",
                        "An empty idle queue is not absence of incoming events", "Display values are not raw authoritative damage",
                        "Do not infer skill IDs, sources, individual hits, timestamps, or rDPS from merged display totals",
                        "SyncBehit stores owner.behit_data only for special_hit; not an all-hit history"],
    }


if __name__ == "__main__":
    result = verify()
    path = BASE / "client_sync_source_proof.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["passed"] else 2)
